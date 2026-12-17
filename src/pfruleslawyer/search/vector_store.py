"""Vector store for semantic search over rules sections using ChromaDB."""

import json
import re
from pathlib import Path

import chromadb
from chromadb.utils import embedding_functions

from pfruleslawyer.core import Section
from pfruleslawyer.extraction import SectionExtractor
from .lemmatizer import Lemmatizer
from .reranker import Reranker, RERANK_WEIGHT, RERANK_CANDIDATES, DEFAULT_RERANKER

# Default embedding model for ChromaDB's default function
DEFAULT_MODEL = "all-MiniLM-L6-v2"

# Score boosts for exact matches
KEYWORD_MATCH_BOOST = 0.2
SUBHEADING_MATCH_BOOST = 0.2
TITLE_MATCH_BOOST = 0.3
# A keyword key held by more sections than this earns proportionally less
# credit: "swift action" tags 109 sections, "animal companion" 155, and a +0.2
# boost to each of them is noise that outranks good semantic hits.
KEYWORD_COMMON_DF = 10
# The closest FAQ passages are always offered to the reranker. FAQ entries
# have no title or subheading boosts, so on retrieval score alone they sit
# at rank 50-110 even when one answers the question outright.
FAQ_LANE_PASSAGES = 8

# Default paths relative to project root
DEFAULT_PERSIST_DIR = Path(__file__).parent.parent.parent.parent / "data" / "vectordb"
DEFAULT_MANIFESTS_DIR = Path(__file__).parent.parent.parent.parent / "data" / "manifests"
DEFAULT_CONFIG_PATH = Path(__file__).parent.parent.parent.parent / "config" / "preprocess_config.yaml"

# All sections (metadata + full content), written at build time
SECTIONS_FILENAME = "sections.json"

# Passage splitting. The default embedder (all-MiniLM-L6-v2 via ONNX) truncates
# at 256 tokens, roughly 1000 characters, so each section is embedded as a set
# of passages around that size and collapsed back to its parent section at
# query time. The section remains the unit that is returned and delivered.
PASSAGE_TARGET_CHARS = 1000
PASSAGE_MAX_CHARS = 1400
PASSAGE_MIN_CHARS = 150
PASSAGE_OVERLAP_CHARS = 150

# Precomputed lemmatized indices
LEMMATIZED_INDICES_FILENAME = "lemmatized_indices.json"
# Bump when lemmatization rules change so stale indices are rebuilt.
# v2: spaCy lemma for known words, Porter only for unknown; markdown escapes stripped.
LEMMATIZED_INDICES_VERSION = 3


def strip_markdown_links(text: str) -> str:
    """Strip markdown links from text, keeping only the link text.

    Converts [link text](url) to just "link text" and removes bare URLs.
    This produces cleaner text for semantic embedding.

    Args:
        text: Markdown text potentially containing links

    Returns:
        Text with links stripped
    """
    # Replace [text](url) with just text
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    # Remove bare URLs (http/https)
    text = re.sub(r'https?://\S+', '', text)
    # Remove image references ![alt](url)
    text = re.sub(r'!\[([^\]]*)\]\([^)]+\)', r'\1', text)
    return text


def fragment_to_heading_text(fragment: str) -> str:
    """Convert URL fragment to searchable heading text.

    Handles common fragment patterns from d20pfsrd.com:
    - 'TOC-Threatened-Squares' -> 'threatened squares'
    - 'class_skills' -> 'class skills'

    Args:
        fragment: URL fragment (without the # prefix)

    Returns:
        Normalized heading text (lowercase)
    """
    # Remove common prefixes
    text = fragment
    if text.upper().startswith("TOC-"):
        text = text[4:]

    # Replace hyphens and underscores with spaces
    text = text.replace("-", " ").replace("_", " ")

    # Normalize whitespace and lowercase
    return " ".join(text.lower().split())


def normalize_url(url: str) -> tuple[str, str | None]:
    """Parse and normalize a URL, extracting base and fragment.

    Args:
        url: Full URL, possibly with fragment

    Returns:
        Tuple of (base_url, fragment) where fragment may be None
    """
    # Split on # to get fragment
    if "#" in url:
        base, fragment = url.split("#", 1)
    else:
        base, fragment = url, None

    # Normalize base URL - ensure consistent trailing slash
    base = base.rstrip("/") + "/"

    return base, fragment


def anchor_key(anchor: str) -> str:
    """Comparison key for an anchor id, link fragment or heading text.

    Links use the site's old fragment style and pages its current one, so
    'TOC-Dexterity-Dex-', 'dexterity_dex' and 'Dexterity (Dex)' must all
    compare equal: the TOC prefix goes, and every run of other characters
    than letters and digits becomes one underscore, with none at the ends.
    """
    text = re.sub(r'^\d*toc[-_]', '', anchor.lower())
    return re.sub(r'[^a-z0-9]+', '_', text).strip('_')


# Old locations that links in the rules text still use -> where the page is now.
MOVED_URL_PARTS = (
    ("/alternative-rule-systems/occult-adventures/", "/alternative-rule-systems/paizo-rules-systems/occult-adventures/"),
    ("/rules-for-monsters/creature-types/universal-monster-rules/", "/rules-for-monsters/universal-monster-rules/"),
    ("/classes/base-classes/summoner-unchained/", "/classes/unchained-classes/summoner-unchained/"),
    ("/paizo---", "/paizo-"),
)

# Only the unchained versions of these classes are indexed. A link to the core
# class page is answered from the unchained page, with a note saying so.
_CLASSES = "https://www.d20pfsrd.com/classes/"
UNCHAINED_PAGES = {
    f"{_CLASSES}core-classes/barbarian/": f"{_CLASSES}unchained-classes/barbarian-unchained/",
    f"{_CLASSES}core-classes/monk/": f"{_CLASSES}unchained-classes/monk-unchained/",
    f"{_CLASSES}core-classes/rogue/": f"{_CLASSES}unchained-classes/rogue-unchained/",
    f"{_CLASSES}base-classes/summoner/": f"{_CLASSES}unchained-classes/summoner-unchained/",
}
UNCHAINED_NOTE = (
    "The linked page is the original (chained) version of this class, which is not in the database. "
    "The sections given here are from the unchained version, whose rules can differ."
)

# Sections of a page listed for the judge when a link does not name one
MAX_LISTED_SECTIONS = 40


def extract_headings_from_content(content: str) -> list[tuple[str, str | None]]:
    """Extract all headings from markdown content with their anchor IDs.

    Args:
        content: Markdown content

    Returns:
        List of (heading_text, anchor_id) tuples. anchor_id may be None.
    """
    headings = []
    for line in content.split('\n'):
        # Match markdown headings (## to ######)
        match = re.match(r'^(#{2,6})\s+(.+)$', line)
        if match:
            heading_text = match.group(2).strip()
            # Extract anchor ID if present: "Heading Text {#anchor_id}"
            anchor_match = re.search(r'\{#([^}]+)\}\s*$', heading_text)
            if anchor_match:
                anchor_id = anchor_match.group(1)
                # Remove anchor from heading text for display matching
                heading_text = heading_text[:anchor_match.start()].strip()
            else:
                anchor_id = None
            headings.append((heading_text, anchor_id))
    return headings


def _heading_text(line: str) -> str | None:
    """Return the heading text of a markdown heading line, else None."""
    match = re.match(r'^#{1,6}\s+(.+?)\s*$', line)
    if not match:
        return None
    text = match.group(1)
    text = re.sub(r'\{#[^}]+\}\s*$', '', text).strip()
    return text.strip('* ')


def _split_long_line(line: str, max_chars: int) -> list[str]:
    """Split a single overlong line at sentence ends, else at spaces."""
    pieces: list[str] = []
    rest = line
    while len(rest) > max_chars:
        window = rest[:max_chars]
        cut = max(window.rfind('. '), window.rfind('! '), window.rfind('? '), window.rfind('| '))
        if cut < max_chars // 2:
            cut = window.rfind(' ')
        if cut <= 0:
            cut = max_chars
        else:
            cut += 1
        pieces.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        pieces.append(rest)
    return pieces


def _hard_split(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split oversized text on line boundaries with a small overlap.

    Lines longer than ``max_chars`` (single-line paragraphs, long table
    rows) are first broken at sentence boundaries.
    """
    lines: list[str] = []
    for line in text.split('\n'):
        if len(line) > max_chars:
            lines.extend(_split_long_line(line, max_chars))
        else:
            lines.append(line)

    pieces: list[str] = []
    current: list[str] = []
    size = 0
    for line in lines:
        if size + len(line) + 1 > max_chars and current:
            pieces.append('\n'.join(current))
            # Carry over trailing lines as overlap for continuity
            carried: list[str] = []
            carried_size = 0
            for prev in reversed(current):
                if carried_size + len(prev) + 1 > overlap:
                    break
                carried.insert(0, prev)
                carried_size += len(prev) + 1
            current = carried
            size = carried_size
        current.append(line)
        size += len(line) + 1
    if current:
        pieces.append('\n'.join(current))
    return pieces


def split_into_passages(
    content: str,
    target_chars: int = PASSAGE_TARGET_CHARS,
    max_chars: int = PASSAGE_MAX_CHARS,
    min_chars: int = PASSAGE_MIN_CHARS,
    overlap: int = PASSAGE_OVERLAP_CHARS,
) -> list[dict]:
    """Split section content into embedding-sized passages.

    Boundaries come from the markdown structure: first at headings, then at
    paragraph breaks, and only as a last resort at line boundaries. Each
    passage records the heading it falls under so the best-matching passage
    can be reported alongside its parent section.

    Args:
        content: Full markdown content of a section
        target_chars: Preferred passage size
        max_chars: Size above which a block is split further
        min_chars: Passages shorter than this are merged into the previous one
        overlap: Characters carried over when splitting on line boundaries

    Returns:
        List of {"heading": str | None, "text": str}, in document order
    """
    # 1. Split at headings
    blocks: list[tuple[str | None, list[str]]] = []
    heading: str | None = None
    lines: list[str] = []
    for line in content.split('\n'):
        h = _heading_text(line)
        if h is not None:
            if lines:
                blocks.append((heading, lines))
            heading = h
            lines = [line]
        else:
            lines.append(line)
    if lines:
        blocks.append((heading, lines))

    # 2. Split oversized blocks at paragraph breaks, then lines
    passages: list[dict] = []
    for heading, block_lines in blocks:
        text = '\n'.join(block_lines).strip()
        if not text:
            continue
        if len(text) <= max_chars:
            passages.append({"heading": heading, "text": text})
            continue

        paragraphs = [p for p in re.split(r'\n\s*\n', text) if p.strip()]
        current: list[str] = []
        size = 0
        for para in paragraphs:
            if len(para) > max_chars:
                if current:
                    passages.append({"heading": heading, "text": '\n\n'.join(current)})
                    current, size = [], 0
                for piece in _hard_split(para, max_chars, overlap):
                    passages.append({"heading": heading, "text": piece})
                continue
            if size + len(para) + 2 > target_chars and current:
                passages.append({"heading": heading, "text": '\n\n'.join(current)})
                current, size = [], 0
            current.append(para)
            size += len(para) + 2
        if current:
            passages.append({"heading": heading, "text": '\n\n'.join(current)})

    # 3. Merge fragments too small to be meaningful on their own. Small
    #    fragments are usually a heading plus a one-line lead-in, so they are
    #    merged forward into what follows them rather than back into the
    #    previous heading's text.
    merged: list[dict] = []
    pending: dict | None = None
    for passage in passages:
        if pending is not None:
            passage = {
                "heading": passage["heading"] or pending["heading"],
                "text": pending["text"] + '\n\n' + passage["text"],
            }
            pending = None
        if len(passage["text"]) < min_chars:
            pending = passage
        else:
            merged.append(passage)
    if pending is not None:
        if merged:
            merged[-1]["text"] += '\n\n' + pending["text"]
        else:
            merged.append(pending)
    return merged


class RulesVectorStore:
    """Vector store for Pathfinder rules sections.

    Sections are embedded as multiple passages (see ``split_into_passages``)
    and collapsed back to their parent section at query time, so the unit of
    retrieval is a passage but the unit of ranking and delivery is a section.
    """

    def __init__(
        self,
        persist_dir: str | Path | None = None,
        manifests_dir: str | Path | None = None,
        embedding_model: str = DEFAULT_MODEL,
        collection_name: str = "pf_rules"
    ):
        """Initialize the vector store.

        Args:
            persist_dir: Directory to persist the ChromaDB database
            manifests_dir: Directory containing manifest JSON files
            embedding_model: Sentence-transformers model name for embeddings
            collection_name: Name of the ChromaDB collection
        """
        self.persist_dir = Path(persist_dir) if persist_dir else DEFAULT_PERSIST_DIR
        self.manifests_dir = Path(manifests_dir) if manifests_dir else DEFAULT_MANIFESTS_DIR
        self.embedding_model = embedding_model
        self.collection_name = collection_name

        # Ensure persist_dir exists
        self.persist_dir.mkdir(parents=True, exist_ok=True)

        # Initialize ChromaDB with persistence
        self.client = chromadb.PersistentClient(path=str(self.persist_dir))

        # Use ChromaDB's default embedding function (uses onnx runtime, no torch needed)
        self.embedding_fn = embedding_functions.DefaultEmbeddingFunction()

        # Get or create collection
        self.collection = self.client.get_or_create_collection(
            name=collection_name,
            embedding_function=self.embedding_fn,
            metadata={"description": "Pathfinder 1e rules sections"}
        )

        # Load keyword index from manifests
        self._keyword_index: dict[str, list[str]] | None = None
        self._subheading_index: dict[str, list[str]] | None = None
        self._title_index: dict[str, list[str]] | None = None
        self._section_metadata: dict[str, dict] | None = None
        self._url_index: dict[str, list[str]] | None = None  # base URL -> section unique_ids
        self._heading_to_section: dict[str, dict[str, str]] | None = None  # base URL -> {heading_text: unique_id}
        self._anchor_id_index: dict[str, dict[str, str]] | None = None  # base URL -> {anchor_id: unique_id}

        # Category-specific search weights
        self._category_weights: dict[str, dict[str, float]] | None = None
        self._config_path = DEFAULT_CONFIG_PATH

        # Disambiguation rules for title matching
        self._disambiguation_rules: dict[str, dict] | None = None

        # All sections with full content, keyed by unique_id. Written at build
        # time; the ChromaDB collection holds only passages and their parent ids.
        # Sections from categories with semantic_weight=0 have no passages and
        # are marked ``embedded: False``.
        self._sections: dict[str, dict] | None = None
        self._sections_path = self.persist_dir / SECTIONS_FILENAME

        # Path to precomputed lemmatized indices
        self._lemmatized_indices_path = self.persist_dir / LEMMATIZED_INDICES_FILENAME

    def warmup(self) -> None:
        """Load everything a query needs so the first query pays no lazy-load cost.

        Loads the section store, the lemmatized indices, the lemmatizer, and
        the ONNX embedding model (about 700ms together). Call once at
        server startup, and build one store per process: these loads are
        per instance, so a store built per request pays them every time.
        """
        self._load_sections()
        self._load_keyword_index()
        self._load_category_weights()
        Lemmatizer().warmup()
        self.embedding_fn(["warmup"])

    def _load_category_weights(self) -> None:
        """Load category weights from config file.

        Weights control how different scoring factors contribute to search ranking
        per category. Categories without explicit weights use the '_default' weights.
        """
        if self._category_weights is not None:
            return

        # Default weights (same as original global constants)
        self._category_weights = {
            "_default": {
                "semantic_weight": 1.0,
                "keyword_boost": KEYWORD_MATCH_BOOST,
                "subheading_boost": SUBHEADING_MATCH_BOOST,
                "title_boost": TITLE_MATCH_BOOST,
                "rerank_weight": RERANK_WEIGHT
            }
        }

        # Try to load from config file
        if self._config_path.exists():
            try:
                import yaml
                with open(self._config_path, encoding="utf-8") as f:
                    config = yaml.safe_load(f)
                if "category_weights" in config:
                    # Merge config weights with defaults
                    for category, weights in config["category_weights"].items():
                        self._category_weights[category] = weights
                # Load disambiguation rules (keys are lemmatized)
                self._disambiguation_rules = config.get("disambiguation_rules", {})
            except (yaml.YAMLError, KeyError):
                pass  # Use defaults if config is invalid

        # Ensure disambiguation_rules is initialized
        if self._disambiguation_rules is None:
            self._disambiguation_rules = {}

    def _get_weights_for_category(self, category: str) -> dict[str, float]:
        """Get search weights for a category.

        Args:
            category: The category name (e.g., "Spells", "Skills")

        Returns:
            Dict with weight values for semantic_weight, keyword_boost,
            subheading_boost, title_boost, and rerank_weight
        """
        self._load_category_weights()

        if category in self._category_weights:
            return self._category_weights[category]
        return self._category_weights["_default"]

    def _load_sections(self) -> dict[str, dict]:
        """Load the section store (metadata + content for every section)."""
        if self._sections is not None:
            return self._sections

        if not self._sections_path.exists():
            raise FileNotFoundError(
                f"{self._sections_path} not found. The index format changed to "
                f"passage embeddings; run `pfrules-vectordb --build` to rebuild."
            )
        with open(self._sections_path, encoding="utf-8") as f:
            self._sections = json.load(f)
        return self._sections

    def _load_keyword_index(self) -> None:
        """Load keyword and subheading indices.

        Tries to load precomputed indices from disk first. If not available
        or version mismatches, falls back to building indices dynamically
        from manifests using lemmatization.
        """
        if self._keyword_index is not None:
            return

        # Try loading precomputed indices first
        if self._load_precomputed_indices():
            return

        # Fall back to building dynamically (slow path)
        self._build_lemmatized_indices()

    def _load_precomputed_indices(self) -> bool:
        """Try to load precomputed lemmatized indices from disk.

        Returns:
            True if successfully loaded, False if file missing or version mismatch.
        """
        if not self._lemmatized_indices_path.exists():
            return False

        try:
            with open(self._lemmatized_indices_path, encoding="utf-8") as f:
                data = json.load(f)

            # Check version
            if data.get("version") != LEMMATIZED_INDICES_VERSION:
                import sys
                print(
                    f"Warning: lemmatized_indices.json version mismatch "
                    f"(got {data.get('version')}, expected {LEMMATIZED_INDICES_VERSION}). "
                    f"Rebuilding indices dynamically.",
                    file=sys.stderr
                )
                return False

            # Load all indices from file
            self._keyword_index = data.get("keyword_index", {})
            self._title_index = data.get("title_index", {})
            self._subheading_index = data.get("subheading_index", {})
            self._section_metadata = data.get("section_metadata", {})
            self._url_index = data.get("url_index", {})
            self._heading_to_section = data.get("heading_to_section", {})
            self._anchor_id_index = data.get("anchor_id_index", {})

            return True

        except (json.JSONDecodeError, IOError) as e:
            import sys
            print(
                f"Warning: Failed to load lemmatized_indices.json: {e}. "
                f"Rebuilding indices dynamically.",
                file=sys.stderr
            )
            return False

    def _build_lemmatized_indices(self) -> None:
        """Build lemmatized indices from manifests.

        This is the slow path that lemmatizes all keywords, titles, and
        subheadings. Called during --build or as fallback when precomputed
        indices are not available.
        """
        self._keyword_index = {}  # lemmatized keyword -> list of section unique_ids
        self._subheading_index = {}  # lemmatized subheading -> list of section unique_ids
        self._title_index = {}  # lemmatized title/anchor_heading -> list of section unique_ids
        self._section_metadata = {}  # unique_id -> section metadata
        self._url_index = {}  # normalized base URL -> list of section unique_ids
        self._heading_to_section = {}  # normalized base URL -> {normalized_heading: unique_id}
        self._anchor_id_index = {}  # normalized base URL -> {anchor_id: unique_id}

        lemmatizer = Lemmatizer()

        def _lemmatize_phrase(phrase: str) -> str:
            """Lemmatize a phrase, preserving word order."""
            lemmas = lemmatizer.lemmatize(phrase)
            return " ".join(lemmas) if lemmas else phrase.lower()

        for manifest_path in self.manifests_dir.glob("**/*.json"):
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)

            source_file = manifest["file"]
            # Use source_path to match vector store IDs (same logic as SectionExtractor)
            source_path = manifest.get("source_path", f"rules/{source_file}")

            source_name = manifest.get("source_name")
            if not source_name:
                source_name = source_file.replace(".md", "").replace("-", " ").title()

            for section in manifest["sections"]:
                unique_id = f"{source_path}::{section['id']}"

                # Store metadata
                self._section_metadata[unique_id] = {
                    "title": section["title"],
                    "description": section["description"],
                    "keywords": section["keywords"],
                    "source_file": source_file,
                    "source_name": source_name,
                    "anchor_heading": section["anchor_heading"],
                    "category": manifest.get("category", "Uncategorized")
                }

                # Index keywords (lemmatized for matching). A section whose
                # keywords lemmatize to the same key ("+2 bonus", "+4 bonus",
                # "+6 bonus" -> "bonus") is listed under it once, so it earns
                # that key's boost once.
                for keyword in section["keywords"]:
                    kw_lemma = _lemmatize_phrase(keyword)
                    uids = self._keyword_index.setdefault(kw_lemma, [])
                    if unique_id not in uids:
                        uids.append(unique_id)

                # Index section title (lemmatized)
                title_lemma = _lemmatize_phrase(section["title"])
                if title_lemma not in self._title_index:
                    self._title_index[title_lemma] = []
                self._title_index[title_lemma].append(unique_id)

                # Index anchor_heading (extract text without # symbols, then lemmatize).
                # A template section whose title qualifies a bare page name
                # ("Battle Spirit" for the H1 "Battle") opts out with
                # index_anchor: false, or the bare word would be a title key anyway.
                anchor = section["anchor_heading"]
                anchor_text = re.sub(r'^[#\s*]+', '', anchor).strip('* ')
                anchor_lemma = _lemmatize_phrase(anchor_text)
                if anchor_lemma != title_lemma and section.get("index_anchor", True):
                    if anchor_lemma not in self._title_index:
                        self._title_index[anchor_lemma] = []
                    self._title_index[anchor_lemma].append(unique_id)

                # Alternate names (monsters: "Barbazu" for "Bearded Devil (Barbazu)")
                # are further title keys for the same section
                for alias in section.get("aliases", []):
                    alias_lemma = _lemmatize_phrase(alias)
                    if alias_lemma in (title_lemma, anchor_lemma):
                        continue
                    self._title_index.setdefault(alias_lemma, [])
                    if unique_id not in self._title_index[alias_lemma]:
                        self._title_index[alias_lemma].append(unique_id)

                # Index by URL for link resolution
                if source_path.startswith("http"):
                    base_url, _ = normalize_url(source_path)

                    # Add to URL index
                    if base_url not in self._url_index:
                        self._url_index[base_url] = []
                    self._url_index[base_url].append(unique_id)

                    # Build heading-to-section mapping from actual content
                    if base_url not in self._heading_to_section:
                        self._heading_to_section[base_url] = {}
                    if base_url not in self._anchor_id_index:
                        self._anchor_id_index[base_url] = {}

                    # Get content from the section store
                    content = self._load_sections().get(unique_id, {}).get("content", "")

                    if content:
                        # Extract headings with anchor IDs from content
                        headings = extract_headings_from_content(content)
                        for heading_text, anchor_id in headings:
                            # Index by heading text (normalized)
                            normalized_heading = heading_text.lower()
                            self._heading_to_section[base_url][normalized_heading] = unique_id

                            # Index by anchor ID if present
                            if anchor_id:
                                self._anchor_id_index[base_url][anchor_id] = unique_id

                            # Index subheading for search (lemmatized)
                            heading_lemma = _lemmatize_phrase(heading_text)
                            if heading_lemma not in self._subheading_index:
                                self._subheading_index[heading_lemma] = []
                            self._subheading_index[heading_lemma].append(unique_id)

    def rebuild_lemmatized_indices(self) -> None:
        """Rebuild and persist the lemmatized indices without re-embedding.

        Use this after a change to lemmatization rules; it is much faster than
        a full ``--build`` because the ChromaDB embeddings are left untouched.
        """
        self._build_lemmatized_indices()
        self._save_lemmatized_indices()

    def _save_lemmatized_indices(self) -> None:
        """Persist precomputed lemmatized indices to disk.

        Called after index_sections() to save indices for fast loading.
        """
        data = {
            "version": LEMMATIZED_INDICES_VERSION,
            "keyword_index": self._keyword_index,
            "title_index": self._title_index,
            "subheading_index": self._subheading_index,
            "section_metadata": self._section_metadata,
            "url_index": self._url_index,
            "heading_to_section": self._heading_to_section,
            "anchor_id_index": self._anchor_id_index,
        }

        with open(self._lemmatized_indices_path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    @staticmethod
    def _fallback_source_name(source_path: str) -> str:
        """Generate a display name from source path when source_name is missing.

        Uses the same logic as processor.get_source_name() for consistency.
        """
        from pfruleslawyer.preprocessing import get_source_name
        return get_source_name(source_path)

    def resolve_link(self, url: str) -> dict:
        """Resolve a URL (with optional fragment) to a section.

        Used to "follow" links in rules content. Handles URLs with fragments
        like #TOC-Threatened-Squares by matching to the appropriate section.

        Args:
            url: Full URL, optionally with fragment (e.g., #TOC-Something)

        Returns:
            Dict with section data including 'content', or error dict with 'error' key.
            Either may carry a 'note' (the unchained page stands in for a core
            class); a link without a fragment to a page of several sections
            returns the first and names the rest in 'other_sections'.
        """
        self._load_keyword_index()

        base_url, fragment = normalize_url(url)

        base_url, note = self._resolve_page(base_url)
        section_ids = self._url_index.get(base_url, []) if base_url else []
        if not section_ids:
            return {"error": "URL not in database", "url": url}

        def found(unique_id: str) -> dict:
            result = self._get_section_result(unique_id)
            if note:
                result["note"] = note
            return result

        # If no fragment, return the first section for this URL and name the rest
        if not fragment:
            result = found(section_ids[0])
            if len(section_ids) > 1:
                result["other_sections"] = self._list_sections(base_url, section_ids[1:])
            return result

        # Exact anchor id first, then the same id or heading in another spelling
        anchor_map = self._anchor_id_index.get(base_url, {})
        if fragment in anchor_map:
            return found(anchor_map[fragment])

        heading_map = self._heading_to_section.get(base_url, {})
        by_key: dict[str, str] = {}
        for name, uid in [*anchor_map.items(), *heading_map.items()]:
            by_key.setdefault(anchor_key(name), uid)
        key = anchor_key(fragment)
        # "Material-Plane1" is the site's suffix for a repeated heading
        for candidate in (key, re.sub(r'(?<=[a-z])\d+$', '', key)):
            if candidate and candidate in by_key:
                return found(by_key[candidate])

        # Try partial/fuzzy match - find heading containing the fragment text
        heading_text = fragment_to_heading_text(fragment)
        if heading_text:
            for heading, uid in heading_map.items():
                if heading_text in heading or heading in heading_text:
                    return found(uid)

        result = {
            "error": "Fragment not found",
            "url": url,
            "fragment": fragment,
            "available_sections": self._list_sections(base_url, section_ids),
        }
        if note:
            result["note"] = note
        return result

    def _resolve_page(self, base_url: str) -> tuple[str | None, str | None]:
        """The indexed page a link's base URL means, and a note for the judge.

        Tries the URL itself, then its current location if the page moved,
        then with a repeated path segment collapsed (old site links like
        /wondrous-items/wondrous-items/ or /ability-scores/ability-scores/),
        then the unchained page for a core class that is not indexed.
        Returns (None, None) when the page is not in the database.
        """
        moved = base_url
        for old, new in MOVED_URL_PARTS:
            moved = moved.replace(old, new)
        collapsed = re.sub(r'/([^/]+)/\1/', r'/\1/', moved)
        for candidate in (base_url, moved, collapsed):
            if candidate in self._url_index:
                return candidate, None
        unchained = UNCHAINED_PAGES.get(collapsed)
        if unchained in self._url_index:
            return unchained, UNCHAINED_NOTE
        return None, None

    def _list_sections(self, base_url: str, section_ids: list[str]) -> list[str]:
        """Sections as "Title (url#anchor)" lines the judge can follow.

        The URL is left off when its anchor does not lead back to the section.
        """
        anchor_map = self._anchor_id_index.get(base_url, {})
        listed = []
        for uid in section_ids[:MAX_LISTED_SECTIONS]:
            metadata = self._section_metadata[uid]
            match = re.search(r'\{#([^}]+)\}\s*$', metadata["anchor_heading"])
            anchor = match.group(1) if match else next((a for a, owner in anchor_map.items() if owner == uid), None)
            linked = anchor is not None and anchor_map.get(anchor) == uid
            listed.append(f"{metadata['title']} ({base_url}#{anchor})" if linked else metadata["title"])
        if len(section_ids) > MAX_LISTED_SECTIONS:
            listed.append(f"... and {len(section_ids) - MAX_LISTED_SECTIONS} more")
        return listed

    def section_content(self, unique_id: str) -> str | None:
        """The markdown text of a section by unique id, or None if unknown."""
        record = self._load_sections().get(unique_id)
        return record.get("content") if record else None

    def _get_section_result(self, unique_id: str) -> dict:
        """Get full section data for a unique_id.

        Args:
            unique_id: Section unique ID (source_path::section_id)

        Returns:
            Dict with section metadata and content
        """
        # Get metadata from our index
        metadata = self._section_metadata.get(unique_id)
        if not metadata:
            return {"error": "Section not found", "id": unique_id}

        # Get full content (original with links) from the section store
        record = self._load_sections().get(unique_id)
        if record is None:
            return {"error": "Section not in vector store", "id": unique_id}
        content = record.get("content", "")

        return {
            "id": unique_id,
            "title": metadata["title"],
            "description": metadata["description"],
            "source_name": metadata["source_name"],
            "anchor_heading": metadata["anchor_heading"],
            "content": content
        }

    @staticmethod
    def _cosine_distance(vec1: list[float], vec2: list[float]) -> float:
        """Compute cosine distance between two vectors.

        Args:
            vec1: First embedding vector
            vec2: Second embedding vector

        Returns:
            Cosine distance (0 = identical, 2 = opposite)
        """
        import math
        dot_product = sum(a * b for a, b in zip(vec1, vec2))
        norm1 = math.sqrt(sum(a * a for a in vec1))
        norm2 = math.sqrt(sum(b * b for b in vec2))
        if norm1 == 0 or norm2 == 0:
            return 1.0
        cosine_similarity = dot_product / (norm1 * norm2)
        # Convert to distance (ChromaDB uses L2, but cosine distance works similarly)
        return 1 - cosine_similarity

    def _find_exact_matches(self, query_text: str) -> dict[str, dict]:
        """Find sections with exact keyword, subheading, or title matches.

        Uses lemmatization to match word variations (e.g., "polymorphed" matches "polymorph").

        Matching is a dictionary lookup of every contiguous n-gram of the
        lemmatized query against the lemmatized keyword, subheading, and
        title indices. The query lemmas and the index keys are both
        space-joined alphabetic tokens, so this is the same as matching each
        key as whole words in the query, but it costs a few hundred lookups
        instead of one regex per key (36,000 keys; ~900ms a query).

        Titles and subheadings are names, and the longest matching name wins:
        a shorter name that occurs only inside a longer matching one ("Freedom"
        and "Movement" inside "Freedom of Movement", "Shield" inside "Shield
        Other") is a different entry whose name happens to overlap, and gets no
        credit for that occurrence. Keywords are topic tags, not names, and are
        not subject to this rule. A keyword shared by many sections says
        little about any of them, so its credit is damped by document
        frequency: full credit up to ``KEYWORD_COMMON_DF`` sections, then
        ``KEYWORD_COMMON_DF / df`` ("swift action" on 109 sections is worth
        0.09 of a match).

        Args:
            query_text: The search query

        Returns:
            Dict mapping unique_id to dict of raw match counts by type
            (keyword_matches, subheading_matches, title_matches) plus
            ``subheadings``, the lemmatized subheadings that matched.
            Counts are unweighted by category (weights are applied in
            query()); keyword counts carry the document-frequency damping.
        """
        self._load_keyword_index()
        self._load_category_weights()

        matches: dict[str, dict] = {}

        # Lemmatize the query for matching against lemmatized indices
        query_lemmas = Lemmatizer().lemmatize(query_text)
        query_lower = query_text.lower()

        def _ensure_entry(uid: str) -> dict:
            if uid not in matches:
                matches[uid] = {
                    "keyword_matches": 0, "subheading_matches": 0, "title_matches": 0, "subheadings": [],
                }
            return matches[uid]

        # Every contiguous n-gram of the query with the character spans where
        # it occurs in " ".join(query_lemmas). Spans let a longer name
        # suppress the shorter names it contains.
        starts: list[int] = []
        pos = 0
        for lemma in query_lemmas:
            starts.append(pos)
            pos += len(lemma) + 1
        ngram_spans: dict[str, list[tuple[int, int]]] = {}
        for i in range(len(query_lemmas)):
            for j in range(i + 1, len(query_lemmas) + 1):
                phrase = " ".join(query_lemmas[i:j])
                span = (starts[i], starts[j - 1] + len(query_lemmas[j - 1]))
                ngram_spans.setdefault(phrase, []).append(span)

        # Keywords: every occurrence of a keyword phrase in the query counts
        # once, damped for keys that tag many sections
        for phrase in ngram_spans:
            uids = self._keyword_index.get(phrase, ())
            if not uids:
                continue
            credit = min(1.0, KEYWORD_COMMON_DF / len(uids))
            for uid in uids:
                _ensure_entry(uid)["keyword_matches"] += credit

        # Locate subheading and title matches before crediting them, so longer
        # names can suppress the shorter names they contain.
        subheading_spans = {
            phrase: spans for phrase, spans in ngram_spans.items() if phrase in self._subheading_index
        }
        title_spans: dict[str, list[tuple[int, int]]] = {}
        for phrase, spans in ngram_spans.items():
            if phrase not in self._title_index:
                continue
            # Disambiguation rules: skip the title if a negative context is present
            rule = self._disambiguation_rules.get(phrase)
            if rule and any(ctx.lower() in query_lower for ctx in rule.get("negative_contexts", [])):
                continue
            title_spans[phrase] = spans

        covering = [
            (len(name), span)
            for found in (title_spans, subheading_spans)
            for name, spans in found.items()
            for span in spans
        ]

        def _stands_alone(name: str, spans: list[tuple[int, int]]) -> bool:
            """Whether some occurrence of name lies outside every longer matched name."""
            return any(
                not any(n > len(name) and c[0] <= s[0] and s[1] <= c[1] for n, c in covering)
                for s in spans
            )

        for subheading, spans in subheading_spans.items():
            if _stands_alone(subheading, spans):
                for uid in self._subheading_index[subheading]:
                    entry = _ensure_entry(uid)
                    entry["subheading_matches"] += 1.0
                    entry["subheadings"].append(subheading)

        for title, spans in title_spans.items():
            if _stands_alone(title, spans):
                for uid in self._title_index[title]:
                    _ensure_entry(uid)["title_matches"] += 1.0

        return matches

    def _prefer_matched_subheading_passages(
        self, results: list[dict], exact_matches: dict[str, dict], query_text: str
    ) -> None:
        """Point each result's best passage at a subheading the query named.

        The passage search keeps the passage closest to the query. For a
        section whose first passage is a short lead-in, that passage carries
        the title, description, and keywords, so it often wins over the
        sub-rule the question is actually about and the rerankers then judge
        the section on a sentence of preamble. When the query matched one of
        the section's subheadings exactly, the passage under that heading is
        what the rerankers and the judge should see, so it replaces the best
        passage. The retrieval score is left as it was.

        A section's own heading is also indexed as a subheading. Matching it
        says nothing about which part of the section is relevant (and its
        passage is often a lead-in or FAQ preamble), so it is ignored.
        """
        lemmatizer = Lemmatizer()

        def _lemma(text: str) -> str:
            lemmas = lemmatizer.lemmatize(text)
            return " ".join(lemmas) if lemmas else text.lower()

        wanted: dict[str, set[str]] = {}
        for result in results:
            matched = exact_matches.get(result["id"], {}).get("subheadings")
            if not matched or result.get("best_passage") is None:
                continue
            headings = set(matched) - {_lemma(result.get("title", ""))}
            if headings:
                wanted[result["id"]] = headings
        if not wanted:
            return

        passages = self.collection.get(
            where={"parent_id": {"$in": list(wanted)}},
            include=["metadatas", "embeddings"],
        )
        query_embedding = self.embedding_fn([query_text])[0]
        heading_lemmas: dict[str, str] = {}
        best: dict[str, dict] = {}
        for meta, embedding in zip(passages["metadatas"], passages["embeddings"]):
            heading = meta.get("heading") or ""
            if not heading:
                continue
            if heading not in heading_lemmas:
                heading_lemmas[heading] = _lemma(heading)
            parent = meta["parent_id"]
            if heading_lemmas[heading] not in wanted[parent]:
                continue
            distance = 2 * self._cosine_distance(query_embedding, embedding)
            if parent not in best or distance < best[parent]["distance"]:
                best[parent] = {"distance": distance, "text": meta.get("text", ""), "heading": heading}

        for result in results:
            chosen = best.get(result["id"])
            if chosen and chosen["text"] != result["best_passage"]:
                result["best_passage"] = chosen["text"]
                result["best_passage_heading"] = chosen["heading"]

    def index_sections(self, sections: list[Section], batch_size: int = 100) -> int:
        """Index sections into the vector store.

        Every section is written to the section store. Sections from
        categories with semantic_weight > 0 are additionally split into
        passages which are embedded in ChromaDB with a ``parent_id`` pointing
        back at the section.

        Args:
            sections: List of Section objects to index
            batch_size: Number of passages to add at a time

        Returns:
            Number of sections indexed
        """
        # Load category weights to determine which sections need embeddings
        self._load_category_weights()

        # Clear existing ChromaDB data
        existing = self.collection.count()
        if existing > 0:
            print(f"Clearing {existing} existing passages from ChromaDB...")
            all_ids = self.collection.get()["ids"]
            for i in range(0, len(all_ids), 5000):
                self.collection.delete(ids=all_ids[i:i + 5000])

        self._sections = {}

        # Build section store and passage list
        passage_ids: list[str] = []
        passage_docs: list[str] = []
        passage_metas: list[dict] = []
        embedded_count = 0

        for section in sections:
            weights = self._get_weights_for_category(section.category)
            embedded = weights.get("semantic_weight", 1.0) != 0
            unique_id = f"{section.source_file}::{section.id}"
            keywords_str = ", ".join(section.keywords)

            self._sections[unique_id] = {
                "title": section.title,
                "description": section.description,
                "keywords": keywords_str,
                "source_file": section.source_file,
                "source_name": section.source_name,
                "anchor_heading": section.anchor_heading,
                "content": section.content,
                "content_length": len(section.content),
                "category": section.category,
                "embedded": embedded,
            }
            if not embedded:
                continue
            embedded_count += 1

            for idx, passage in enumerate(split_into_passages(section.content)):
                text = strip_markdown_links(passage["text"])
                if idx == 0:
                    doc_text = (
                        f"Title: {section.title}\n"
                        f"Description: {section.description}\n"
                        f"Keywords: {keywords_str}\n\n{text}"
                    )
                else:
                    heading = passage["heading"] or section.title
                    doc_text = f"Title: {section.title}\nSection: {heading}\n\n{text}"

                passage_ids.append(f"{unique_id}#p{idx}")
                passage_docs.append(doc_text)
                passage_metas.append({
                    "parent_id": unique_id,
                    "passage_index": idx,
                    "heading": passage["heading"] or "",
                    "title": section.title,
                    "category": section.category,
                    # Raw passage (links intact) for reranking and display
                    "text": passage["text"],
                })

        print(
            f"Indexing {len(sections)} sections "
            f"({embedded_count} embedded as {len(passage_ids)} passages, "
            f"{len(sections) - embedded_count} metadata-only)..."
        )

        for i in range(0, len(passage_ids), batch_size):
            self.collection.add(
                ids=passage_ids[i:i + batch_size],
                documents=passage_docs[i:i + batch_size],
                metadatas=passage_metas[i:i + batch_size],
            )
            done = min(i + batch_size, len(passage_ids))
            if done % 1000 < batch_size or done == len(passage_ids):
                print(f"  Embedded {done}/{len(passage_ids)} passages")

        # Persist the section store
        with open(self._sections_path, "w", encoding="utf-8") as f:
            json.dump(self._sections, f)
        print(f"Saved {len(self._sections)} sections to {self._sections_path}")

        # Build and persist lemmatized indices for fast loading at query time
        print("Building lemmatized indices...")
        self._build_lemmatized_indices()
        self._save_lemmatized_indices()
        print(f"Saved lemmatized indices to {self._lemmatized_indices_path}")

        return len(sections)

    def query(
        self,
        query_text: str,
        n_results: int = 5,
        include_content: bool = True,
        rerank: bool = True,
        reranker_model: str | None = None,
        original_query: str | None = None
    ) -> list[dict]:
        """Query the vector store for relevant sections.

        Semantic search runs over passages; each section's semantic score is
        the best score among its passages, and the matching passage is
        returned as ``best_passage`` for reranking and display. Exact
        keyword/subheading/title matches add boosts, and a reranker can
        reorder the top candidates. The ``FAQ_LANE_PASSAGES`` closest FAQ
        passages are always among those candidates, whatever their
        retrieval rank.

        Args:
            query_text: The search query
            n_results: Maximum number of results to return
            include_content: Whether to include full content in results
            rerank: Whether to use cross-encoder reranking (default True)
            reranker_model: Reranker model to use (default: jev)
            original_query: The original user question (for reranker context
                           when the search query differs from the original question)

        Returns:
            List of result dicts with id, title, description, score, and optionally content.
            If rerank=True, results include 'rerank_score' and are sorted by it.
        """
        sections = self._load_sections()

        # Get exact keyword/subheading matches
        exact_matches = self._find_exact_matches(query_text)

        # Fetch enough passages that the top sections are well represented;
        # several passages of one section can land in the top results.
        section_n = max(n_results * 3, len(exact_matches) + n_results, 20)
        passage_n = min(section_n * 5, 300, max(self.collection.count(), 1))
        results = self.collection.query(
            query_texts=[query_text],
            n_results=passage_n,
            include=["metadatas", "distances"]
        )

        # Collapse passages to parents, keeping the best passage per section
        best_by_parent: dict[str, dict] = {}
        for meta, distance in zip(results["metadatas"][0], results["distances"][0]):
            parent = meta["parent_id"]
            if parent not in best_by_parent or distance < best_by_parent[parent]["distance"]:
                best_by_parent[parent] = {
                    "distance": distance,
                    "text": meta.get("text", ""),
                    "heading": meta.get("heading") or None,
                }

        # FAQ lane: FAQ entries have no title or subheading boosts, so on
        # semantic score alone they rarely reach the rerank pool even when
        # one answers the question outright (pre-rerank rank 55-113 for the
        # five FAQs the answer benchmark missed, while the reranker put them
        # first when it saw them). The closest few are always candidates.
        lane_ids: set[str] = set()
        if rerank and FAQ_LANE_PASSAGES:
            faq = self.collection.query(
                query_texts=[query_text],
                n_results=FAQ_LANE_PASSAGES,
                where={"category": "FAQ"},
                include=["metadatas", "distances"],
            )
            for meta, distance in zip(faq["metadatas"][0], faq["distances"][0]):
                parent = meta["parent_id"]
                lane_ids.add(parent)
                if parent not in best_by_parent or distance < best_by_parent[parent]["distance"]:
                    best_by_parent[parent] = {
                        "distance": distance,
                        "text": meta.get("text", ""),
                        "heading": meta.get("heading") or None,
                    }

        def _get_raw_matches(uid: str) -> dict:
            """Get raw match counts for a uid, defaulting to zeros."""
            return exact_matches.get(
                uid, {"keyword_matches": 0, "subheading_matches": 0, "title_matches": 0, "subheadings": []}
            )

        def _apply_category_weights(
            semantic_score: float,
            raw_matches: dict[str, float],
            category: str
        ) -> tuple[float, float, float, float, float]:
            """Apply category-specific weights to compute final score.

            Returns:
                Tuple of (final_score, weighted_semantic, keyword_boost, subheading_boost, title_boost)
            """
            weights = self._get_weights_for_category(category)

            # Apply weights to each component
            weighted_semantic = semantic_score * weights.get("semantic_weight", 1.0)
            keyword_boost = raw_matches["keyword_matches"] * weights.get("keyword_boost", KEYWORD_MATCH_BOOST)
            subheading_boost = raw_matches["subheading_matches"] * weights.get("subheading_boost", SUBHEADING_MATCH_BOOST)
            title_boost = raw_matches["title_matches"] * weights.get("title_boost", TITLE_MATCH_BOOST)

            final_score = weighted_semantic + keyword_boost + subheading_boost + title_boost
            return final_score, weighted_semantic, keyword_boost, subheading_boost, title_boost

        def _make_result(uid: str, distance: float, best: dict | None) -> dict | None:
            record = sections.get(uid)
            if record is None:
                return None
            category = record.get("category", "Uncategorized")
            raw_semantic_score = 0.0 if distance == float("inf") else 1 / (1 + distance)
            final_score, weighted_semantic, keyword_boost, subheading_boost, title_boost = _apply_category_weights(
                raw_semantic_score, _get_raw_matches(uid), category
            )
            return {
                "id": uid,
                "title": record["title"],
                "description": record["description"],
                "keywords": record["keywords"],
                "source_file": record["source_file"],
                "source_name": record.get("source_name") or self._fallback_source_name(record["source_file"]),
                "category": category,
                "distance": distance,
                "score": final_score,
                "semantic_score": weighted_semantic,
                "keyword_boost": keyword_boost,
                "subheading_boost": subheading_boost,
                "title_boost": title_boost,
                "best_passage": best["text"] if best else None,
                "best_passage_heading": best["heading"] if best else None,
                # Original content with links from the section store. Always
                # attached here so rerankers can read it; stripped below
                # when include_content is False.
                "content": record.get("content"),
            }

        results_by_id: dict[str, dict] = {}
        for uid, best in best_by_parent.items():
            result = _make_result(uid, best["distance"], best)
            if result is not None:
                results_by_id[uid] = result

        # Add any exact matches not reached by the passage search
        missing_ids = [uid for uid in exact_matches if uid not in results_by_id and uid in sections]
        if missing_ids:
            embedded_ids = [uid for uid in missing_ids if sections[uid].get("embedded", True)]
            metadata_only_ids = [uid for uid in missing_ids if not sections[uid].get("embedded", True)]

            # Metadata-only sections carry no semantic score
            for uid in metadata_only_ids:
                result = _make_result(uid, float("inf"), None)
                if result is not None:
                    results_by_id[uid] = result

            # Embedded sections: score their passages against the query embedding
            if embedded_ids:
                query_embedding = self.embedding_fn([query_text])[0]
                extra = self.collection.get(
                    where={"parent_id": {"$in": embedded_ids}},
                    include=["metadatas", "embeddings"]
                )
                extra_best: dict[str, dict] = {}
                for meta, embedding in zip(extra["metadatas"], extra["embeddings"]):
                    # ChromaDB's default space is squared L2, which for unit
                    # vectors equals 2 * cosine distance; match that scale.
                    distance = 2 * self._cosine_distance(query_embedding, embedding)
                    parent = meta["parent_id"]
                    if parent not in extra_best or distance < extra_best[parent]["distance"]:
                        extra_best[parent] = {
                            "distance": distance,
                            "text": meta.get("text", ""),
                            "heading": meta.get("heading") or None,
                        }
                for uid in embedded_ids:
                    best = extra_best.get(uid)
                    result = _make_result(uid, best["distance"] if best else float("inf"), best)
                    if result is not None:
                        results_by_id[uid] = result

        # Sort by score and return top n
        sorted_results = sorted(results_by_id.values(), key=lambda x: x["score"], reverse=True)

        # Filter out results with zero retrieval score - they weren't truly retrieved
        # (e.g., categories with semantic_weight=0 that had no title/keyword match)
        sorted_results = [r for r in sorted_results if r["score"] > 0]

        # Take top candidates for reranking. The reranker can only promote what
        # it sees, so hand it a pool well beyond n_results.
        candidates = sorted_results[:max(n_results * 2, RERANK_CANDIDATES)] if rerank else sorted_results[:n_results]
        if lane_ids:
            have = {r["id"] for r in candidates}
            candidates += [r for r in sorted_results if r["id"] in lane_ids and r["id"] not in have]

        # Where the query named one of a section's subheadings, show the
        # rerankers and the judge the passage under that heading.
        self._prefer_matched_subheading_passages(candidates, exact_matches, query_text)

        # Apply cross-encoder reranking if requested
        if rerank and candidates:
            reranker = Reranker(reranker_model or DEFAULT_RERANKER)

            # Create weight getter for category-specific rerank weights
            def get_rerank_weight(category: str) -> float:
                weights = self._get_weights_for_category(category)
                return weights.get("rerank_weight", RERANK_WEIGHT)

            candidates = reranker.rerank(
                query_text, candidates, weight_getter=get_rerank_weight, original_query=original_query
            )
            # Take top n after reranking
            candidates = candidates[:n_results]

        # Remove content=None if not requested
        if not include_content:
            for r in candidates:
                del r["content"]

        return candidates

    def get_stats(self) -> dict:
        """Get statistics about the vector store."""
        passage_count = self.collection.count()
        stats = {
            "passage_count": passage_count,
            "embedding_model": self.embedding_model,
            "persist_dir": str(self.persist_dir),
        }
        if self._sections_path.exists():
            sections = self._load_sections()
            stats["section_count"] = len(sections)
            stats["embedded_section_count"] = sum(1 for r in sections.values() if r.get("embedded", True))
        else:
            stats["section_count"] = 0
            stats["embedded_section_count"] = 0
        # Kept for callers that only know the old field name
        stats["document_count"] = stats["section_count"]
        return stats


def build_index(
    rules_dir: str | Path | None = None,
    manifests_dir: str | Path | None = None,
    persist_dir: str | Path | None = None
) -> RulesVectorStore:
    """Build the vector index from sections.

    Args:
        rules_dir: Directory containing markdown rules files
        manifests_dir: Directory containing manifest JSON files
        persist_dir: Directory to persist the vector database

    Returns:
        The initialized RulesVectorStore
    """
    # Load sections
    extractor = SectionExtractor(rules_dir=rules_dir, manifests_dir=manifests_dir)
    sections = extractor.load_all_sections()
    print(f"Loaded {len(sections)} sections")

    # Create and populate vector store
    store = RulesVectorStore(persist_dir=persist_dir, manifests_dir=manifests_dir)
    store.index_sections(sections)

    print(f"\nIndex built successfully!")
    print(f"Stats: {store.get_stats()}")

    return store
