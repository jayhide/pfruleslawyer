# Search Module

Vector-based semantic search over rules sections.

## Files

- `vector_store.py` - `RulesVectorStore` class using ChromaDB
- `lemmatizer.py` - `Lemmatizer` singleton for word normalization
- `reranker.py` - `Reranker` singleton for cross-encoder, LLM, and Jev reranking

## Key Classes

### RulesVectorStore
Main search interface using ChromaDB for embeddings.

```python
store = RulesVectorStore()
results = store.query("how does grappling work", n_results=5)
```

Features:
- Semantic similarity search over passages, collapsed to their parent section
- Exact keyword/title matching with configurable boosts
- Cross-encoder reranking for improved relevance
- Category-specific weights (e.g., spells use title-only matching)
- Link resolution with URL fragment support

### Passages and parent collapse

The default embedder truncates at 256 tokens (~1,000 characters) and about half the sections are longer than that, so a section is not embedded as one document. `split_into_passages()` splits its content at markdown headings, then at paragraph breaks, then at line or sentence boundaries, into passages of roughly 1,000 characters (hard cap 1,400 plus a small overlap). Fragments under 150 characters are merged forward into what follows them so a heading's lead-in stays with its own body.

Each passage is stored in ChromaDB with `parent_id`, `passage_index`, `heading`, and its raw `text`. The first passage of a section is prefixed with the title, description, and keywords; later ones with the title and their heading.

At query time `query()` fetches several hundred passages, keeps the best distance per `parent_id`, and continues with the existing boost and rerank pipeline on sections. Each result carries `best_passage` and `best_passage_heading`, which the rerankers score and `format_context()` reports to the judge as "Most relevant subsection". The section remains the unit that is ranked, deduplicated, linked, and delivered.

Exact-match sections not reached by the passage search are scored by embedding the query and taking the best cosine distance over their passages (scaled to match ChromaDB's squared-L2 space).

The first passage of a section is often a short lead-in (a heading plus one sentence; 99 of the 1,201 multi-passage sections have one under 300 characters), and because it carries the title, description, and keywords it tends to be the closest passage for a question that uses those keywords. The rerankers then judge the section on a sentence of preamble: for "Does Freedom of Movement mean I'm unaffected by difficult terrain?" the Terrain and Obstacles lead-in scored 0.14 with ms-marco while the Difficult Terrain passage scored 0.68. So when the query matched one of the section's subheadings exactly, `_prefer_matched_subheading_passages()` swaps `best_passage` to the passage under that heading (the closest one, if the heading spans several) for the rerank candidates. The retrieval score is unchanged; only what the rerankers and the judge see changes. A match on the section's own heading is ignored: it does not say which part is relevant, and swapping to it moved the Charge section from its "Movement During a Charge" passage to its FAQ lead-in.

### Lemmatizer
Hybrid spaCy + Porter stemmer for word normalization.
- Markdown escapes (`\*`, `\_`) are stripped before tokenizing. Without this, spaCy glues the backslash to the preceding word and drops it, so "Focusing Attack\*" indexed as just "focus".
- Words spaCy knows (present in its `lemma_index` lookup table) keep spaCy's lemma: "grappled" -> "grapple", "divination" -> "divination".
- Words spaCy does not know fall back to the Porter stem of the surface form: "polymorphed" -> "polymorph", "spellcasting"/"spellcaster" -> "spellcast".
- Stemming everything (the old behaviour) merged unrelated words such as divine/divination and wit/witness, producing false title matches.
- `warmup()` method eagerly loads spaCy model to avoid first-query latency
- `is_known_word()` says whether spaCy lists a word as an English base form; monster preprocessing uses it to tell an alternate name ("Barbazu") from a qualifier ("Giant").
- Changing normalization rules requires bumping `LEMMATIZED_INDICES_VERSION` and running `pfrules-vectordb --rebuild-indices`.

### Reranker
Reranking models for improving search result relevance.

Available models:
- `ms-marco`: Fast cross-encoder (`cross-encoder/ms-marco-MiniLM-L-6-v2`), ~50-200ms. Used automatically when `TYPESAFE_API_KEY` is not set.
- `bge-large`: Higher quality cross-encoder (`BAAI/bge-reranker-large`), ~100-400ms
- `llm-haiku`: LLM-based reranker using Claude Haiku 4.5, ~200-500ms
- `jev` (default): TypeSafe's Jev model (`jev-latest`) via `typesafe-sdk`; needs `TYPESAFE_API_KEY`. About 220ms for 30 candidates.

The LLM reranker evaluates passage relevance on a 1-5 scale, which is normalized linearly to 0-1. On API errors or parse failures, it falls back to neutral scores (3).

The Jev reranker sends each candidate once with two yes/no questions: "does this candidate contain the rules text that answers the question?" and "does it define a key game term the question uses?" (criteria in `JEV_ANSWERS_*` and `JEV_DEFINES_*`). Jev returns a probability of "yes" for each; the higher one is the 0-1 rerank score, and both are kept on the result as `jev_answers` and `jev_defines`. The second question exists because Jev anchors tightly on the literal "answers the question" and otherwise scores a spell's own entry around 0.6-0.7 when the spell text does not mention the detail asked about. Jev takes one state per request, so the 30 candidates are 30 HTTP calls (90-190ms each), all issued at once on a thread pool of `JEV_MAX_WORKERS` (30); 12 workers took ~400ms, 30 take ~220ms. Each call sends a state object with `question` (the original user question), `search_query` (only when it differs), and a `candidate` with title, source, description, and the section's rules text: the full `text` when it fits in `JEV_CONTENT_CHARS` (4,000 characters, which covers every spell and feat and most sections), otherwise the best-matching `passage` (1,500 characters), or the head of the text for long sections reached by title match only. Markdown links are stripped first, since spell headers are mostly URLs. A failed call scores neutral (0.5). When `TYPESAFE_API_KEY` is not set, `rerank()` warns once and delegates to the `ms-marco` cross-encoder instead (`FALLBACK_RERANKER`). Jev is priced per input token (about $0.001 per search) with free output. Because the noul is a probability rather than a degree of relevance, strong candidates often tie near 1.0 and the retrieval score separates them.

`sentence_transformers` (and torch) is imported lazily inside `_ensure_model()`, not at module load: it costs about 2s of startup and the default Jev reranker never needs it.

Cross-encoders emit logits; these are normalized with a sigmoid so the score is absolute (a logit of -6 is ~0, +4 is ~0.98). A min-max over the candidate set was used previously, which handed the best candidate a full score even when the model judged every candidate irrelevant.

Cross-encoders score each document as `title (source) - description Keywords: ...` followed by the section's best-matching passage when it has one. The passage is what lets a long section be judged on its relevant part rather than its summary. The LLM reranker sees a 500-character excerpt of the passage.

When the search query differs from the original user question (the LLM agent issues terse sub-queries), cross-encoders score each document against both and keep the higher score. The LLM reranker sees both in its prompt.

The reranker receives the top `RERANK_CANDIDATES` (30) retrieval candidates, or `2 * n_results` if larger. It then combines its normalized score with the retrieval score using per-category weights from `config/preprocess_config.yaml` (default: 50% rerank, 50% retrieval).

Retrieval scores are not bounded to 0-1: the semantic score sits around 0.4-0.55 and each keyword/subheading/title boost adds 0.2-1.0 on top. With a 0.5 rerank weight, a confident reranker can lift a semantic-only hit over one or two stacked boosts, but a strong title match with a mediocre rerank score still wins.

## Index Files

`data/vectordb/` holds three things, all written by `--build`:
- `chroma.sqlite3` - passages and their embeddings (only for categories with `semantic_weight > 0`)
- `sections.json` - every section's metadata and full content, keyed by unique id, with an `embedded` flag. Content is served from here, never from ChromaDB.
- `lemmatized_indices.json` - keyword, title, subheading, and URL indices (see below)

Sections from categories with `semantic_weight: 0` (spells, feats, archetypes, monsters) are in `sections.json` only and are reached through title matching.

A section's `title_index` keys are its title, its anchor heading when that differs, and any `aliases` listed in its manifest (monster pages: "Nalfeshnee Demon", "Barbazu"; see `src/pfruleslawyer/preprocessing/CLAUDE.md`). Aliases are index keys only; results still carry the section's title.

## Precomputed Lemmatized Indices

During `--build`, lemmatized indices are precomputed and saved to `data/vectordb/lemmatized_indices.json`. This eliminates the 600-1400ms latency that would otherwise occur on first query when indices are built dynamically. `--rebuild-indices` regenerates only this file (no re-embedding), which is the right tool after a lemmatizer change.

**File format** (`lemmatized_indices.json`):
```json
{
  "version": 2,
  "keyword_index": {"<lemmatized_keyword>": ["<unique_id>", ...]},
  "title_index": {"<lemmatized_title>": ["<unique_id>", ...]},
  "subheading_index": {"<lemmatized_subheading>": ["<unique_id>", ...]},
  "section_metadata": {"<unique_id>": {...}},
  "url_index": {"<normalized_url>": ["<unique_id>", ...]},
  "heading_to_section": {"<url>": {"<heading>": "<unique_id>"}},
  "anchor_id_index": {"<url>": {"<anchor_id>": "<unique_id>"}}
}
```

**Warmup and sharing**: `RulesVectorStore.warmup()` loads the section store, the lemmatized indices, the lemmatizer, and the ONNX embedding model (about 700ms together). These loads are per instance, so build one store per process and reuse it: the web server keeps one in `streaming.get_store()`, warmed at startup, and `interactive_mode()` builds one for the session. A store built per request paid about 500ms of reloads on every question.

**Backward compatibility**: If `lemmatized_indices.json` is missing (e.g., old builds), indices are built dynamically on first query. A version mismatch prints a warning and also triggers dynamic rebuild.

## Exact Matching

`_find_exact_matches()` lemmatizes the query and looks up every contiguous n-gram of it (about a hundred for a sentence) in the keyword, subheading, and title indices. The query lemmas and the index keys are both space-joined alphabetic tokens (spaCy `is_alpha` tokens, lowercased), so an n-gram equality is the same thing as a whole-word regex match of the key against the lemmatized query. The previous implementation ran one regex per index key (36,000 keys) and took about 900ms per query; the lookup takes under 2ms, with identical output over 1,300 test queries.

## Longest Matching Name Wins

Titles and subheadings are names. When a longer name matches the query, shorter names that occur only inside it get no credit for that occurrence: "Freedom" and "Movement" inside "Freedom of Movement", "Shield" inside "Shield Other", "Armor" inside "Medium Armor". Without this, the spell Freedom scored the same full title boost as Freedom of Movement, and two "Movement" sections stacked title, subheading, and keyword boosts to outrank both the spell and the terrain rules. A separate occurrence still counts ("Does Shield stack with Shield Other?" matches both spells), and keywords are topic tags rather than names, so they are exempt. Implemented in `_find_exact_matches()` from the character spans of the matched n-grams: a name is credited only when one of its spans is not covered by a longer matched name's span. Title-only sections whose only match was subsumed end with a zero score and drop out of retrieval.

## Title Disambiguation

Titles that match common words can cause false positives (e.g., "Medium" archetype matching "medium armor" queries). The `disambiguation_rules` config section defines negative contexts that suppress title matches:

```python
# In _find_exact_matches(), before title matching:
if title in self._disambiguation_rules:
    negative_contexts = self._disambiguation_rules[title].get("negative_contexts", [])
    if any(ctx.lower() in query_lower for ctx in negative_contexts):
        continue  # Skip this title
```

Rules are defined in `config/preprocess_config.yaml` with lemmatized keys.
