"""Character options index: search options by what they do.

The rules index reaches feats, spells, archetypes, talents and items only by
title, which is right for rulings and useless for building a character, where
finding the names is the job. This is a second ChromaDB collection over the
same sections, one document set per option, embedded by its effect text
(``option_facets.effect_text``) and filterable by kind, class, level, race and
price. It lives next to the rules collection in the same ``chroma.sqlite3``
and its records (facets, summary, prerequisite graph) in ``options.json``.

Facets become flat metadata keys because Chroma filters only scalars:
``c_<class>`` is True on an option a class can take, ``cl_<class>`` the
character level it becomes available to that class (0 when unknown), and
``min_level`` the same for options open to anyone (0 when unknown). An unknown
level passes every level filter: a facet is never guessed.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from .option_facets import KINDS, OptionRecord, option_record
from .vector_store import DEFAULT_PERSIST_DIR, SECTIONS_FILENAME, split_into_passages

OPTIONS_COLLECTION = "pf_options"
OPTIONS_FILENAME = "options.json"
OPTIONS_VERSION = 1

# The options collection has its own embedder. On the builder benchmark's raw
# recall (config/builder_benchmark.yaml, goal as one query, 2026-10-27) the
# rules index's all-MiniLM-L6-v2 found 0.23 of the expected options in the top
# 40, bge-small 0.33, bge-base 0.35, e5-base 0.32 and bge-large 0.40 (0.50 vs
# 0.32 with one query per kind). Adding a BM25 lane by rank fusion moved it by
# at most 0.04, so there is none. bge models want an instruction on queries
# and none on documents.
OPTIONS_EMBEDDER = "BAAI/bge-large-en-v1.5"
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
EMBED_BATCH = 64

# Kinds that belong to one class; feats, traits, races and items are open to all.
CLASS_BOUND_KINDS = {"spell", "archetype", "class_option", "class_feature"}

# Rows per search_options call. 15 was the first default; a row is about 150
# characters, and on the 2026-10-27 review the options a survey needed often
# sat at ranks 15-40 (Combat Reflexes at 69 for "extra attacks of opportunity
# with a reach weapon"), while a reranker over the pool was a wash. Twice the
# rows per call is the cheap half of the fix.
SEARCH_DEFAULT_N = 30
SEARCH_MAX_N = 40
# Passages fetched per requested option before collapsing to parents.
PASSAGES_PER_RESULT = 6
MAX_PASSAGES = 400

ROW_PREREQ_CHARS = 140


def _key(cls: str) -> str:
    """Metadata-safe form of a class name ("unchained rogue" -> "unchained_rogue")."""
    return re.sub(r'[^a-z0-9]+', '_', cls.lower()).strip('_')


def normalize_name(name: str) -> str:
    """Title form used for exact lookup: lowercase, plain apostrophes, no punctuation or tags."""
    n = name.lower().replace('’', "'").replace('‘', "'")
    n = re.sub(r'\((?:ex|su|sp)\)', '', n)
    n = re.sub(r'[^a-z0-9\' ]+', ' ', n)
    return re.sub(r'\s+', ' ', n).strip()


def _strip_paren(name: str) -> str:
    return re.sub(r'\s*\([^)]*\)\s*', ' ', name).strip()


def class_variants(cls: str) -> list[str]:
    """A class name and the forms the index may use for it ("rogue" also matches "unchained rogue")."""
    c = cls.strip().lower()
    out = [c]
    if c in ("rogue", "monk", "barbarian", "summoner"):
        out.append(f"unchained {c}")
    if c.startswith("unchained "):
        out.append(c[len("unchained "):])
    return out


# "This feat counts as having Combat Expertise ... for the purposes of meeting
# the prerequisites of ..." (Dirty Fighting, Guarded Charge, Two-Weapon Grace)
_COUNTS_AS_RE = re.compile(
    r"(?:counts?|treated|treat (?:this feat|you|it)) as (?:if (?:you|it) (?:had|has) )?(?:having )?(?:the )?"
    r"(.+?)(?: feats?)?(?: for (?:the )?purposes?| when )")


def build_feat_graph(records: dict[str, dict]) -> None:
    """Resolve feat prerequisite names to feat ids, in place.

    Adds ``requires`` (ids of feats named in the prerequisite line),
    ``required_by`` (the reverse) and ``counts_as`` (feats whose text says it
    counts as them for meeting prerequisites) to feat records; needs the
    records' effect text. Names that do not resolve
    (skills, ability scores, class features) stay in the prerequisite text.
    """
    by_name: dict[str, list[str]] = {}
    for uid, r in records.items():
        if r["kind"] == "feat":
            by_name.setdefault(normalize_name(r["title"]), []).append(uid)
    for r in records.values():
        r.pop("requires", None)
        r.pop("required_by", None)
        r.pop("counts_as", None)
    for uid, r in records.items():
        if r["kind"] != "feat":
            continue
        counts_as = []
        for m in _COUNTS_AS_RE.finditer(r.get("effect") or ""):
            for name in re.split(r",| and | or ", m.group(1)):
                for target in by_name.get(normalize_name(name), []):
                    if target != uid and target not in counts_as:
                        counts_as.append(target)
        if counts_as:
            r["counts_as"] = counts_as
        if not r.get("prerequisites"):
            continue
        requires: list[str] = []
        for part in re.split(r'[,;]|\bor\b|\band\b', r["prerequisites"]):
            name = normalize_name(_strip_paren(part).rstrip('.'))
            for target in by_name.get(name, []):
                if target != uid and target not in requires:
                    requires.append(target)
        if requires:
            r["requires"] = requires
            for target in requires:
                records[target].setdefault("required_by", []).append(uid)


def _racial_feat_race(rec: dict, races: set[str]) -> str | None:
    """The race a racial feat's prerequisite line names, if any known race."""
    text = (rec.get("prerequisites") or "").lower()
    for race in sorted(races, key=len, reverse=True):
        if re.search(rf'\b{re.escape(race)}\b', text):
            return race
    return None


def metadata_for(rec: dict) -> dict:
    """Flat Chroma metadata for one option record."""
    meta = {
        "parent_id": rec["id"],
        "kind": rec["kind"],
        "subkind": rec.get("subkind") or "",
        "race": rec.get("race") or "",
        "class_bound": rec["kind"] in CLASS_BOUND_KINDS,
        "min_level": rec.get("min_level") or 0,
        "price_gp": rec["price_gp"] if rec.get("price_gp") is not None else -1,
    }
    for cls in rec.get("classes") or []:
        k = _key(cls)
        meta[f"c_{k}"] = True
        meta[f"cl_{k}"] = (rec.get("class_levels") or {}).get(cls) or 0
    for ft in rec.get("feat_types") or []:
        meta[f"ft_{_key(ft)}"] = True
    return meta


_KIND_LABELS = {
    "feat": "Feat", "spell": "Spell", "archetype": "Archetype", "trait": "Trait", "race": "Race",
    "racial_trait": "Alternate racial trait", "item": "Item", "class_feature": "Class feature",
    "class_option": "Class option",
}


def passages_for(rec: dict) -> list[str]:
    """The texts embedded for one option: its effect text in passages, each headed by the option's name."""
    label = _KIND_LABELS.get(rec["kind"], rec["kind"])
    head = f"{label}: {rec['title']}."
    effect = rec.get("effect") or rec.get("summary") or ""
    parts = split_into_passages(effect) if effect else []
    if not parts:
        return [head]
    return [f"{head} {p['text']}" for p in parts]


def where_clause(kind: str | list[str] | None = None, classes: list[str] | None = None,
                 max_level: int | None = None, race: str | None = None,
                 subkind: str | None = None, max_price_gp: int | None = None,
                 feat_type: str | None = None) -> dict | None:
    """Chroma `where` for the search filters; None when there are none."""
    conds: list[dict] = []
    if kind:
        kinds = [kind] if isinstance(kind, str) else list(kind)
        conds.append({"kind": kinds[0]} if len(kinds) == 1 else {"kind": {"$in": kinds}})
    if subkind:
        conds.append({"subkind": subkind.lower()})
    if feat_type:
        conds.append({f"ft_{_key(feat_type)}": True})
    if race:
        r = race.strip().lower()
        conds.append({"race": {"$in": ["", r]}})
    keys = []
    for cls in classes or []:
        for v in class_variants(cls):
            if _key(v) not in keys:
                keys.append(_key(v))
    if keys:
        if max_level is not None:
            per_class = [{"$and": [{f"c_{k}": True}, {f"cl_{k}": {"$lte": max_level}}]} for k in keys]
            open_to_all = {"$and": [{"class_bound": False}, {"min_level": {"$lte": max_level}}]}
        else:
            per_class = [{f"c_{k}": True} for k in keys]
            open_to_all = {"class_bound": False}
        conds.append({"$or": [open_to_all] + per_class})
    elif max_level is not None:
        conds.append({"min_level": {"$lte": max_level}})
    if max_price_gp is not None:
        conds.append({"price_gp": {"$lte": max_price_gp}})
    if not conds:
        return None
    return conds[0] if len(conds) == 1 else {"$and": conds}


def format_row(rec: dict, n: int | None = None) -> str:
    """One compact line block for a search result: what the builder browses."""
    tag = rec["kind"]
    if rec.get("subkind"):
        tag += f"/{rec['subkind']}"
    bits = []
    levels = rec.get("class_levels") or {}
    if rec["kind"] == "spell" and levels:
        bits.append(", ".join(f"{c} {l}" for c, l in sorted(levels.items(), key=lambda x: (x[1], x[0]))))
    elif rec.get("classes"):
        bits.append("/".join(rec["classes"]) + (f" lvl {rec['min_level']}" if rec.get("min_level") else ""))
    elif rec.get("min_level"):
        bits.append(f"lvl {rec['min_level']}+")
    if rec.get("race"):
        bits.append(rec["race"])
    if rec.get("price_gp") is not None:
        bits.append(f"{rec['price_gp']:,} gp")
    head = f"{n}. " if n is not None else "- "
    line = f"{head}{rec['title']} [{tag}]"
    if bits:
        line += f" ({'; '.join(bits)})"
    out = [line, f"   {rec.get('summary') or ''}"]
    if rec.get("prerequisites"):
        p = rec["prerequisites"]
        if len(p) > ROW_PREREQ_CHARS:
            p = p[:ROW_PREREQ_CHARS - 1].rsplit(' ', 1)[0] + "…"
        out.append(f"   Prereq: {p}")
    return "\n".join(out)


class OptionEmbedder:
    """Sentence-transformers embedder for the options collection (GPU when available).

    Imported lazily: torch and the model cost several seconds and about a
    gigabyte, which only the builder should pay.
    """

    _models: dict = {}

    def __init__(self, name: str = OPTIONS_EMBEDDER):
        self.name = name

    def _model(self):
        model = self._models.get(self.name)
        if model is None:
            import torch
            from sentence_transformers import SentenceTransformer
            device = "cuda" if torch.cuda.is_available() else "cpu"
            model = SentenceTransformer(self.name, device=device)
            model.max_seq_length = min(512, model.max_seq_length)
            self._models[self.name] = model
        return model

    def documents(self, texts: list[str]) -> list[list[float]]:
        return self._model().encode(texts, batch_size=EMBED_BATCH, normalize_embeddings=True,
                                    show_progress_bar=False).tolist()

    def query(self, text: str) -> list[float]:
        return self._model().encode(QUERY_INSTRUCTION + text, normalize_embeddings=True).tolist()


class OptionsIndex:
    """The options collection and its records.

    Pass the rules `store` to share its Chroma client and embedding model;
    without one, a client is opened on `persist_dir`.
    """

    def __init__(self, persist_dir: str | Path | None = None, store=None, embedder: OptionEmbedder | None = None):
        self.persist_dir = Path(persist_dir) if persist_dir else (
            store.persist_dir if store is not None else DEFAULT_PERSIST_DIR)
        self._store = store
        self._client = store.client if store is not None else None
        self.embedder = embedder or OptionEmbedder()
        self._collection = None
        self._records: dict[str, dict] | None = None
        self._by_name: dict[str, list[str]] | None = None
        self.records_path = self.persist_dir / OPTIONS_FILENAME

    # -- storage -----------------------------------------------------------

    def _ensure_client(self):
        if self._client is None:
            import chromadb
            self._client = chromadb.PersistentClient(path=str(self.persist_dir))
        return self._client

    @property
    def collection(self):
        if self._collection is None:
            # Embeddings are computed here, not by Chroma (see OptionEmbedder).
            self._collection = self._ensure_client().get_or_create_collection(
                name=OPTIONS_COLLECTION, embedding_function=None,
                metadata={"description": "Pathfinder 1e character options by effect text",
                          "embedder": self.embedder.name, "hnsw:space": "cosine"},
            )
        return self._collection

    @property
    def records(self) -> dict[str, dict]:
        if self._records is None:
            if not self.records_path.exists():
                raise FileNotFoundError(
                    f"{self.records_path} not found; run `pfrules-vectordb --build-options`.")
            with open(self.records_path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("embedder", self.embedder.name) != self.embedder.name:
                raise RuntimeError(
                    f"options index was built with {data['embedder']}, not {self.embedder.name}; "
                    f"run `pfrules-vectordb --build-options`.")
            self._records = data["records"]
        return self._records

    def available(self) -> bool:
        return self.records_path.exists()

    def warmup(self) -> None:
        self.records  # noqa: B018 - loads options.json
        self._name_index()
        self.collection.count()
        self.embedder.query("warmup")

    # -- build -------------------------------------------------------------

    def _records_from_sections(self, sections: dict[str, dict] | None) -> dict[str, dict]:
        """Option records (with effect text) for every option section, feat graph included."""
        if sections is None:
            with open(self.persist_dir / SECTIONS_FILENAME, encoding="utf-8") as f:
                sections = json.load(f)
        records: dict[str, dict] = {}
        for uid, section in sections.items():
            rec: OptionRecord | None = option_record(uid, section)
            if rec is not None:
                records[uid] = rec.to_dict()

        races = {r["race"] for r in records.values() if r.get("race")}
        for r in records.values():
            if r["kind"] == "feat" and r.get("subkind") == "racial" and not r.get("race"):
                r["race"] = _racial_feat_race(r, races)
        build_feat_graph(records)
        return records

    def _write_records(self, records: dict[str, dict]) -> None:
        # Effect text is kept out of options.json; it is re-derivable and large.
        stored = {uid: {k: v for k, v in r.items() if k != "effect"} for uid, r in records.items()}
        with open(self.records_path, "w", encoding="utf-8") as f:
            json.dump({"version": OPTIONS_VERSION, "embedder": self.embedder.name, "records": stored},
                      f, ensure_ascii=False)
        self._records = stored
        self._by_name = None

    def _embedded_option_ids(self) -> set[str]:
        """Ids of the options in the collection, checked to come from this embedder."""
        # Not `self.collection`: that would create a missing collection.
        try:
            collection = self._ensure_client().get_collection(OPTIONS_COLLECTION, embedding_function=None)
        except Exception as e:
            raise RuntimeError("no options collection; run `pfrules-vectordb --build-options`.") from e
        built_with = {(collection.metadata or {}).get("embedder")}
        if self.records_path.exists():
            with open(self.records_path, encoding="utf-8") as f:
                built_with.add(json.load(f).get("embedder"))
        other = built_with - {None, self.embedder.name}
        if other:
            raise RuntimeError(
                f"options index was built with {', '.join(sorted(other))}, not {self.embedder.name}; "
                f"run `pfrules-vectordb --build-options`.")
        # Passage ids are "<option id>::o<i>".
        return {pid.rpartition("::o")[0] for pid in collection.get(include=[])["ids"]}

    def rebuild_records(self, sections: dict[str, dict] | None = None) -> dict:
        """Rewrite options.json from the section store without re-embedding.

        For changes to the row summary, prerequisite parsing or the feat graph,
        which live only in options.json. The collection's embeddings and filter
        metadata are untouched, so a change to the effect text or to a facet
        still needs `build()`. A few seconds, no GPU.

        Raises RuntimeError, leaving options.json alone, when the collection was
        embedded with another model or holds a different set of options.
        """
        embedded = self._embedded_option_ids()
        records = self._records_from_sections(sections)
        added, removed = len(records.keys() - embedded), len(embedded - records.keys())
        if added or removed:
            raise RuntimeError(
                f"the sections no longer match the embedded options ({added} not embedded, {removed} gone); "
                f"run `pfrules-vectordb --build-options`.")
        self._write_records(records)
        return {"options": len(records)}

    def build(self, sections: dict[str, dict] | None = None, batch_size: int = 200,
              verbose: bool = True) -> dict:
        """Rebuild the options collection and options.json from the section store."""
        records = self._records_from_sections(sections)

        client = self._ensure_client()
        try:
            client.delete_collection(OPTIONS_COLLECTION)
        except Exception:  # absent on a first build
            pass
        self._collection = None
        collection = self.collection

        ids, docs, metas = [], [], []
        for uid, rec in records.items():
            meta = metadata_for(rec)
            for i, text in enumerate(passages_for(rec)):
                ids.append(f"{uid}::o{i}")
                docs.append(text)
                metas.append({**meta, "passage_index": i})
        total = len(ids)
        for start in range(0, total, batch_size):
            chunk = docs[start:start + batch_size]
            collection.add(ids=ids[start:start + batch_size], documents=chunk,
                           embeddings=self.embedder.documents(chunk),
                           metadatas=metas[start:start + batch_size])
            if verbose:
                done = min(start + batch_size, total)
                print(f"\r  embedded {done:,}/{total:,} option passages", end="", file=sys.stderr)
        if verbose:
            print(file=sys.stderr)

        self._write_records(records)
        counts: dict[str, int] = {}
        for r in records.values():
            counts[r["kind"]] = counts.get(r["kind"], 0) + 1
        return {"options": len(records), "passages": total, "embedder": self.embedder.name, "by_kind": counts}

    # -- query -------------------------------------------------------------

    def search(self, query: str, kind: str | list[str] | None = None, classes: list[str] | None = None,
               max_level: int | None = None, race: str | None = None, subkind: str | None = None,
               max_price_gp: int | None = None, feat_type: str | None = None,
               n: int = SEARCH_DEFAULT_N, exclude_ids: set[str] | None = None) -> list[dict]:
        """Options whose effect text is closest to `query`, filtered by the facets.

        Returns option records (without effect text) with a `distance`, best first.
        """
        if isinstance(kind, list) and not kind:
            kind = None
        if isinstance(kind, str) and kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}; one of {', '.join(KINDS)}")
        n = max(1, min(n, SEARCH_MAX_N))
        where = where_clause(kind=kind, classes=classes, max_level=max_level, race=race,
                             subkind=subkind, max_price_gp=max_price_gp, feat_type=feat_type)
        exclude_ids = exclude_ids or set()
        n_passages = min(MAX_PASSAGES, (n + len(exclude_ids)) * PASSAGES_PER_RESULT)
        kwargs = {"query_embeddings": [self.embedder.query(query)], "n_results": n_passages,
                  "include": ["metadatas", "distances"]}
        if where:
            kwargs["where"] = where
        res = self.collection.query(**kwargs)
        best: dict[str, float] = {}
        for meta, dist in zip(res["metadatas"][0], res["distances"][0]):
            pid = meta["parent_id"]
            if pid in exclude_ids:
                continue
            if pid not in best or dist < best[pid]:
                best[pid] = dist
        ranked = sorted(best.items(), key=lambda x: x[1])[:n]
        out = []
        for pid, dist in ranked:
            rec = self.records.get(pid)
            if rec is None:
                continue
            out.append({**rec, "distance": round(dist, 4)})
        return out

    def _name_index(self) -> dict[str, list[str]]:
        if self._by_name is None:
            idx: dict[str, list[str]] = {}
            for uid, r in self.records.items():
                for name in {normalize_name(r["title"]), normalize_name(_strip_paren(r["title"]))}:
                    if name:
                        idx.setdefault(name, []).append(uid)
            self._by_name = idx
        return self._by_name

    def find(self, name: str, kind: str | None = None) -> list[dict]:
        """Options whose title is `name` (case, punctuation and tags aside).

        Falls back to titles that contain the name when nothing matches exactly.
        """
        idx = self._name_index()
        key = normalize_name(name)
        uids = list(dict.fromkeys(idx.get(key, []) + idx.get(normalize_name(_strip_paren(name)), [])))
        if not uids and len(key) >= 4:
            uids = [u for k, us in idx.items() if key in k for u in us][:12]
        recs = [self.records[u] for u in dict.fromkeys(uids)]
        if kind:
            recs = [r for r in recs if r["kind"] == kind] or recs
        return recs

    def feat_chain(self, name: str) -> dict | None:
        """The prerequisite tree above a feat and the feats that build on it."""
        feats = [r for r in self.find(name, kind="feat") if r["kind"] == "feat"]
        if not feats:
            return None
        root = feats[0]

        def up(uid: str, seen: set[str]) -> list[dict]:
            out = []
            for t in self.records[uid].get("requires", []):
                if t in seen:
                    continue
                seen.add(t)
                out.append({"record": self.records[t], "requires": up(t, seen)})
            return out

        def down(uid: str, depth: int, seen: set[str]) -> list[dict]:
            if depth == 0:
                return []
            out = []
            for t in self.records[uid].get("required_by", []):
                if t in seen:
                    continue
                seen.add(t)
                out.append({"record": self.records[t], "leads_to": down(t, depth - 1, seen)})
            return out

        return {"record": root, "requires": up(root["id"], {root["id"]}),
                "leads_to": down(root["id"], 2, {root["id"]})}


def format_feat_chain(chain: dict) -> str:
    """Render a feat_chain() tree as indented text."""
    lines = [format_row(chain["record"])]

    def walk(nodes: list[dict], key: str, depth: int):
        for node in nodes:
            r = node["record"]
            pre = f" (prereq: {r['prerequisites']})" if r.get("prerequisites") else ""
            lines.append(f"{'  ' * depth}- {r['title']}{pre}")
            walk(node.get(key, []), key, depth + 1)

    if chain["requires"]:
        lines.append("Requires (feats):")
        walk(chain["requires"], "requires", 1)
    else:
        lines.append("Requires no other feat.")
    if chain["leads_to"]:
        lines.append("Leads to (feats that require it, two steps):")
        walk(chain["leads_to"], "leads_to", 1)
    return "\n".join(lines)
