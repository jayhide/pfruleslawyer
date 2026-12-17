# Search Module

Vector-based semantic search over rules sections.

## Files

- `vector_store.py` - `RulesVectorStore` class using ChromaDB
- `lemmatizer.py` - `Lemmatizer` singleton for word normalization
- `reranker.py` - `Reranker` singleton for cross-encoder, LLM, and Jev reranking
- `snippets.py` - Snippet selection for lookup mode (which part of a section to show)
- `extractive.py` - Optional lookup tier: Claude Haiku picks verbatim quotes, verified against the text
- `option_facets.py` - Character options: which sections are options, their facets (kind, classes, levels, race, prerequisites, price) and effect text
- `options.py` - `OptionsIndex`: the builder's second collection, options searched by what they do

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

### FAQ lane

The Paizo FAQ entries (category `FAQ`) have no title or subheading boosts: their title is the whole question, which no query repeats. On semantic score alone (0.4-0.7) they compete against sections stacking boosts up to +1.4, so the FAQ that settles a question sat at pre-rerank rank 55-113 for five of the answer benchmark's misses and never reached the 30-candidate rerank pool, although Jev ranked it first or second whenever it was in the pool. `query()` therefore runs a second, filtered Chroma query (`where={"category": "FAQ"}`, about 0.13s) for the `FAQ_LANE_PASSAGES` (8) closest FAQ passages and appends their sections to the rerank candidates when they are not already there. They are scored like any other result; only pool membership is guaranteed. The lane is skipped when `rerank=False`, since without a reranker there is nothing to promote them. Measured on `pfrules-bench` with Jev: 7/10 cases to 8/10 from the lane alone, 9/10 with the keyword dedupe below.

The first passage of a section is often a short lead-in (a heading plus one sentence; 99 of the 1,201 multi-passage sections have one under 300 characters), and because it carries the title, description, and keywords it tends to be the closest passage for a question that uses those keywords. The rerankers then judge the section on a sentence of preamble: for "Does Freedom of Movement mean I'm unaffected by difficult terrain?" the Terrain and Obstacles lead-in scored 0.14 with ms-marco while the Difficult Terrain passage scored 0.68. So when the query matched one of the section's subheadings exactly, `_prefer_matched_subheading_passages()` swaps `best_passage` to the passage under that heading (the closest one, if the heading spans several) for the rerank candidates. The retrieval score is unchanged; only what the rerankers and the judge see changes. A match on the section's own heading is ignored: it does not say which part is relevant, and swapping to it moved the Charge section from its "Movement During a Charge" passage to its FAQ lead-in.

### Lemmatizer
Hybrid spaCy + Porter stemmer for word normalization.
- Markdown escapes (`\*`, `\_`) are stripped before tokenizing. Without this, spaCy glues the backslash to the preceding word and drops it, so "Focusing Attack\*" indexed as just "focus".
- Words spaCy knows (present in its `lemma_index` lookup table) keep spaCy's lemma: "grappled" -> "grapple", "divination" -> "divination".
- Words spaCy does not know fall back to the Porter stem of the surface form: "polymorphed" -> "polymorph", "spellcasting"/"spellcaster" -> "spellcast".
- Stemming everything (the old behaviour) merged unrelated words such as divine/divination and wit/witness, producing false title matches.
- `warmup()` method eagerly loads spaCy model to avoid first-query latency
- `lemmatize_with_spans()` returns `(lemma, start, end, is_stop)` per word with character offsets into the input; lookup-mode highlighting uses it. It does not strip markdown escapes (that would shift offsets), so callers pass cleaned text.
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

### Snippets (lookup mode)

`snippets.select_snippets(query, results)` attaches a display excerpt to each search result for lookup mode, which returns results without the judge. It changes what is shown, never the ranking. Per result:

1. **Short sections are shown whole.** At or under `SHORT_SECTION_CHARS` (900) after cleaning, the whole section is the snippet, minus its own heading line.
2. **Longer sections are rescored per passage.** For the top `RESCORE_SECTIONS` (5) results the section is re-split with `split_into_passages()` and every passage is scored against the query by the local ms-marco cross-encoder (`default_scorer`; about 20-40 pairs, 75-150ms). The best passage is the snippet source. The retrieval only ever looked at the passage closest by embedding, which for Grapple (11k chars) was the "Move" passage when the question was about being grappled; the cross-encoder picks "If You Are Grappled". Title-only sections (spells, feats, items, monsters) have no passage at all and get one the same way. Results past the limit keep the retrieval's `best_passage`, else their first passage. Table-of-contents passages and passages that are mostly link URLs (`is_link_soup`) are never candidates. If the cross-encoder fails to load, the retrieval passage is used.
3. **A passage over `SNIPPET_MAX_CHARS` (600) is windowed** to the run of consecutive sentences, within the cap, that covers the most distinct query lemmas; ties go to the earliest run (the lead-in of a passage reads better than its tail). `truncated_start`/`truncated_end` say where it was cut. A passage that begins mid-paragraph (a hard split) is first widened back to its paragraph start (`widen_to_paragraph`, up to 400 chars).

Text is cleaned for plain display (`clean_text`): heading markers and `{#anchor}` ids removed, links unwrapped to their text, bold markers and markdown escapes dropped. The leading heading line is dropped when it names the section or sub-heading the snippet is labelled with (prefix match in either direction, so "Freedom of Movement (Su)" matches the title "Freedom of Movement (Su) (Liberator)").

Query terms are the query's content-word lemmas (`query_lemmas`: stop words and a few question words removed, lemmas under 3 chars dropped except rules abbreviations like "dc"); every word of the snippet with a matching lemma is returned as a `[start, end]` span in `highlights`, so "feet" is marked for "5-foot" and "grappled" for "grapple".

A snippet record is `{text, heading, whole_section, truncated_start, truncated_end, highlights, highlight_kind, extracted}` plus a `source_text` key (the full cleaned text the snippet was cut from) that `rag.lookup` strips before returning records. `heading` is the sub-heading the snippet sits under, or None for the section itself; the lookup deep link follows it. `warmup()` loads the cross-encoder (about 2s); the web server calls it at startup.

### Extractive tier (lookup mode, optional)

`extractive.extract_quotes(question, [(label, text), ...])` asks Claude Haiku (`EXTRACT_MODEL`, `claude-haiku-5-5`, effort low) for the sentences in each passage that bear on the question, copied verbatim: at most two quotes per passage, each a complete sentence or run of sentences, plus each quote's **key**, the shortest phrase inside it that states the part of the rule the question turns on, as a JSON object keyed by passage number (`{"1": [{"quote": "...", "key": "..."}]}`; plain strings are accepted as quotes without a key). It is one call for all passages (about 1s; roughly $0.0002 per lookup) and is off unless the lookup asks for it. The user still reads only rules text:

- Every quote is located in its passage with `locate_quote()`: exact substring first, then with whitespace runs and curly quotes/dashes allowed to differ (the model normalizes them). A paraphrase, a dropped clause or a quote over `EXTRACT_MAX_QUOTE_CHARS` (600) is rejected and logged, and the passage keeps its heuristic snippet.
- A key is located the same way, but inside its own quote; a key that is not verbatim is dropped while the quote is kept.
- Returns an `Extraction` with one list of `(start, end)` quote spans per passage, the parallel `keys` (a span inside the quote, or None), the token usage and `cost_usd`. Any API error, parse failure or `refusal` stop sets `failed` and returns empty spans, so the heuristic snippets stand.
- `snippets.apply_quotes(snippet, spans, lemmas, keys=...)` rewrites a snippet's `text` to the quotes joined by " … ", sets `truncated_start`/`truncated_end` from where the quotes sit in `source_text`, and marks `extracted: True`. When any key phrase survived, the `highlights` are the key phrases mapped into the joined text and `highlight_kind` is `"answer"`; otherwise the query-term highlights are recomputed as usual (`"terms"`). For "Can I cast from a wand while grappled without provoking AOO?" the Wands section is quoted with "doesn't provoke attacks of opportunity" and "A wand may be used while grappling" marked.

Turning thinking off was measured and made no latency difference on Haiku 5.5, so the call leaves thinking at its default with `output_config.effort: low` (sent through `extra_body`, since the pinned SDK 0.75 has no `output_config` kwarg).

### Options index (character builder)

The rules index reaches option categories (feats, spells, archetypes, talents, items, traits) only by title, which is right for rulings and useless for building a character, where finding the names is the job. `OptionsIndex` is a second ChromaDB collection, `pf_options`, in the same `chroma.sqlite3`, over the same `sections.json`, with its records in `data/vectordb/options.json`. `pfrules-vectordb --build` rebuilds it after the rules index; `--build-options` rebuilds it alone (about 2.5 minutes on a GPU).

**What is in it.** `option_facets.option_record()` turns a section into an option when its category is a pickable one (`CATEGORY_KINDS`): kinds `feat`, `spell`, `archetype`, `trait`, `race`, `racial_trait`, `item` (weapons, wondrous items, named magic items, weapon and armor special abilities), `class_option` (the per-class option categories in `CLASS_OPTION_CATEGORIES`: talents, hexes, arcana, domains, bloodlines, mysteries...) and `class_feature` (the `Classes` sections, prestige classes included). Monster, achievement, betrayal, caravan, damnation and local feats are left out, as are class level tables and the proficiency/class skill boilerplate. About 16,400 options in 19,700 passages.

**What is embedded.** The effect text, not the page: a feat's flavor line, Benefit and Special; a spell's DESCRIPTION block; an item's DESCRIPTION up to its construction requirements; an archetype's lead paragraph plus the first sentence of each altered feature; a trait's Benefit or Drawback; for everything else the text minus headings, tables of contents, source lines and ad text. Stat lines are facets instead. Long effects are split with `split_into_passages()` and each passage is headed "Feat: Expert Sniper." and so on; results collapse to the best passage per option.

**Embedder.** The options collection has its own: `BAAI/bge-large-en-v1.5` (`OptionEmbedder`, sentence-transformers, GPU when available, with bge's query instruction on queries only). Measured on the builder benchmark's raw recall (goal as one query, top 40 / one query per kind, top 15 each): all-MiniLM-L6-v2 0.23 / 0.32, bge-small 0.33 / 0.41, bge-base 0.35 / 0.41, e5-base 0.32 / 0.40, bge-large 0.40 / 0.50. A BM25 lane fused by reciprocal rank moved bge-large by at most 0.04 and is not used. Embeddings are computed by `OptionEmbedder` and passed to Chroma (`embedding_function=None`, cosine space); `options.json` records the embedder and a mismatch refuses to load. torch and the model (about 1.3GB) are imported lazily, so only builder use pays for them.

**Facets.** Parsed from the page structure, never guessed (an unparsable facet stays empty): `subkind` (feat folder: combat, general, racial, teamwork...; spell school; trait type from the URL; item slot or type; class option category), `classes` and `class_levels` (a spell's `**Level**` line, split on "/"; an archetype's class folder; the class option category's classes; a class feature's "Class: X" source), `min_level` (the character level a spell first becomes castable by its earliest class, from the caster progression in `spell_unlock_level()`; the level in a class feature's opening lines; a prerequisite's BAB, character level or class level), `race` (alternate racial traits, race traits, racial feats), `prerequisites` (the line as text) with `prereq_facets` (BAB, character level, caster level, class levels), `price_gp` and `feat_types`.

Chroma filters scalar metadata only, so facets are flattened: `c_<class>` true on an option the class can take, `cl_<class>` the level it opens to that class (0 when unknown), `class_bound` for the kinds that belong to a class, `min_level` (0 when unknown), `race` ("" when open to all), `price_gp` (-1 when unknown), `ft_<type>`. `where_clause()` builds the filter: a class filter keeps class-bound options of that class (the chained class names include the unchained version) and every option open to all; `max_level` compares `cl_<class>` or `min_level`, and an unknown level passes. `search()` returns option records with a `distance` (`SEARCH_DEFAULT_N` 30 rows, `SEARCH_MAX_N` 40; the default was 15 until the 2026-10-27 review found needed options sitting at ranks 15-40 while a cross-encoder over the pool was a wash). `format_row()` renders the compact row the builder browses (title, kind/subkind, who and when, one-line summary, prerequisites cut at 140 characters).

**Row summary.** `summary_text()` is the one line that says what an option does. For feats, class options and traits it is the first sentence of the **Benefit** field (the effect text opens with the flavor line, and "Your quick ranged attacks make you difficult to locate" says nothing about Expert Sniper's -10; Spell Focus read "Choose a school of magic."); a lead under `SUMMARY_MIN_CHARS` (60) keeps the next sentence too ("Choose one type of weapon. You gain a +1 bonus..."). Items skip the "This ability can only be placed on melee weapons" restriction that opens many weapon and armor special abilities (`_PLACEMENT_RE`). Everything else gets the effect text's opening sentence(s), capped at 160 characters. Changing the summary, the prerequisite parsing or the feat graph needs only `pfrules-vectordb --rebuild-option-records` (`rebuild_records()`, about 6 seconds, no GPU): those live in `options.json`; the embeddings and filter metadata are untouched, so a change to the effect text or a facet still needs `--build-options`. It refuses, leaving `options.json` as it was, when the collection was embedded with another model or the sections hold a different set of options than the collection.

**Lookup and prerequisite graph.** `find(name)` matches titles with case, punctuation and ability tags aside, falling back to titles containing the name. At build time `build_feat_graph()` resolves each feat's prerequisite line against feat titles (split on commas, semicolons, "and", "or"; parentheticals such as a weapon choice dropped) into `requires` and the reverse `required_by`; names that are skills, ability scores or class features stay text. `feat_chain(name)` walks the tree up and two steps down; `format_feat_chain()` renders it.

## Index Files

`data/vectordb/` holds three things, all written by `--build`:
- `chroma.sqlite3` - passages and their embeddings (only for categories with `semantic_weight > 0`)
- `sections.json` - every section's metadata and full content, keyed by unique id, with an `embedded` flag. Content is served from here, never from ChromaDB.
- `lemmatized_indices.json` - keyword, title, subheading, and URL indices (see below)

Sections from categories with `semantic_weight: 0` (spells, feats, archetypes, monsters) are in `sections.json` only and are reached through title matching.

A section's `title_index` keys are its title, its anchor heading when that differs, and any `aliases` listed in its manifest (monster pages: "Nalfeshnee Demon", "Barbazu"; class option pages: "Battle Oracle" for the Battle mystery; see `src/pfruleslawyer/preprocessing/CLAUDE.md`). Aliases are index keys only; results still carry the section's title. A section with `index_anchor: false` in its manifest skips the anchor key: template sections whose title qualifies a bare page name ("Battle Spirit", "Cloud Subdomain", "Air Elemental School") set it, since indexing the H1 "Battle" would make that word a title key again.

## Precomputed Lemmatized Indices

During `--build`, lemmatized indices are precomputed and saved to `data/vectordb/lemmatized_indices.json`. This eliminates the 600-1400ms latency that would otherwise occur on first query when indices are built dynamically. `--rebuild-indices` regenerates only this file (no re-embedding), which is the right tool after a lemmatizer change.

**File format** (`lemmatized_indices.json`):
```json
{
  "version": 3,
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

`_find_exact_matches()` lemmatizes the query and looks up every contiguous n-gram of it (about a hundred for a sentence) in the keyword, subheading, and title indices. A keyword key credits each of its sections `min(1, KEYWORD_COMMON_DF / df)` of a match, where `df` is the number of sections holding the key and `KEYWORD_COMMON_DF` is 10: a key on ten or fewer sections is worth a full match, "attack of opportunity" (51 sections) a fifth of one, "swift action" (109) a tenth, "animal companion" (155) and the class-overview tags "hit die"/"role"/"alignment" (170-180) next to nothing. Before this, 116 keys shared by more than 20 sections each handed +0.2 to all of them on any query that used the phrase, which is noise rather than evidence. The build also lists a section once per key: the alchemist's Poison Resistance had keywords "+2 bonus", "+4 bonus", "+6 bonus", all lemmatizing to "bonus", and earned +0.60 for it on bow, ray and armor questions (410 sections had such duplicates). The query lemmas and the index keys are both space-joined alphabetic tokens (spaCy `is_alpha` tokens, lowercased), so an n-gram equality is the same thing as a whole-word regex match of the key against the lemmatized query. The previous implementation ran one regex per index key (36,000 keys) and took about 900ms per query; the lookup takes under 2ms, with identical output over 1,300 test queries.

## Longest Matching Name Wins

Titles and subheadings are names. When a longer name matches the query, shorter names that occur only inside it get no credit for that occurrence: "Freedom" and "Movement" inside "Freedom of Movement", "Shield" inside "Shield Other", "Armor" inside "Medium Armor". Without this, the spell Freedom scored the same full title boost as Freedom of Movement, and two "Movement" sections stacked title, subheading, and keyword boosts to outrank both the spell and the terrain rules. A separate occurrence still counts ("Does Shield stack with Shield Other?" matches both spells), and keywords are topic tags rather than names, so they are exempt. Implemented in `_find_exact_matches()` from the character spans of the matched n-grams: a name is credited only when one of its spans is not covered by a longer matched name's span. Title-only sections whose only match was subsumed end with a zero score and drop out of retrieval.

## Following Links

`resolve_link(url)` turns a link in the rules text into a section (the judge's `follow_link`). Links use the site's old URLs, pages their current ones, so both halves are normalized:

- **Page** (`_resolve_page()`): the URL itself, then its current location (`MOVED_URL_PARTS`: Occult Adventures, universal monster rules, `paizo---` folders), then with a repeated path segment collapsed (`/ability-scores/ability-scores/`), then, for core barbarian, monk, rogue and summoner, the unchained page (`UNCHAINED_PAGES`) with a `note` telling the judge which version it got.
- **Fragment**: the exact anchor id, then `anchor_key()` equality against the page's anchor ids and headings (`TOC-Dexterity-Dex-`, `dexterity_dex` and "Dexterity (Dex)" share a key; a digit glued to the last word, as in `Material-Plane1`, is dropped if needed), then the old substring match.
- A link with no fragment to a page of several sections returns the first and names the rest in `other_sections`; an unknown fragment returns an error with `available_sections`. Both list up to `MAX_LISTED_SECTIONS` (40) as "Title (url#anchor)".

`rag.format_followed_section()` and `rag.format_link_error()` render these for the judge; notes and lists stay out of the section's `content`, so cite mode cannot quote them. Measured 2026-12-17 over the 54,012 absolute d20pfsrd links in embedded sections: failures went from 15,061 (28%) to 4,286 (8%). Most of the rest are pages that are not indexed (planes, poisons, diseases, familiars, adventuring gear). Page-relative links (`#burn_ex`) still do not resolve.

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
