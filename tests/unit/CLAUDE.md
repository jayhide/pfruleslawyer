# Unit Tests

Fast unit tests that don't require external resources (database, vector store, API calls).

## Files

- `test_disambiguation.py` - Tests for title disambiguation in vector store
- `test_preprocess_sections.py` - Tests for source name generation and suffix stripping
- `test_lemmatizer.py` - Tests for lemmatizer normalization (markdown escapes, known-word lemmas, stemmer fallback)
- `test_passages.py` - Tests for `split_into_passages()` (heading boundaries, forward merging, size limits)
- `test_splitter.py` - Tests for deterministic manifest splitting and extractor end-heading/id matching
- `test_link_tables.py` - Tests for compact delivery of link-heavy reference sections
- `test_reranker.py` - Tests for reranker module (LLM, Jev, and cross-encoder)
- `test_rules_lawyer_dedup.py` - Tests for search result deduplication
- `test_citations.py` - Tests for source numbering (`SourceRegistry`), `[Sn]` marker parsing, citation resolution and d20pfsrd deep-link anchors
- `test_conversation.py` - Tests for follow-up questions: registry restore, follow-up history, and `answer_rules_question()` with a fake Anthropic client
- `test_benchmark.py` - Tests for `cli.benchmark` case matching and pass/fail evaluation
- `test_monsters.py` - Tests for bestiary statblock parsing, monster titles/aliases, third-party detection and the entry content filters

## Test Coverage

### test_conversation.py

Tests for follow-up questions in `pfruleslawyer.rag.rules_lawyer`:

- `TestSourceRegistryRestore` - `SourceRegistry.from_sources()` continues numbering, keeps numbers of known sections, exposes `ids`, rejects out-of-order records
- `TestStartFollowup` - Follow-up prompt appended after the prior history without mutating it; `tool_limit_results()` closes every tool_use
- `TestAnswerConversation` - With a fake client and store: the first answer returns a serializable conversation; a follow-up skips the initial search, sends the full history, numbers new sections after old ones, resolves citations across both questions; a turn cut off at the tool-call limit leaves valid history

### test_disambiguation.py

Tests for `pfruleslawyer.search.vector_store` disambiguation:

- `TestDisambiguationRules` - Negative context detection suppressing title matches (e.g., "medium armor" query should not match "Medium" archetype)
- `TestDisambiguationConfigLoading` - Loading disambiguation_rules from config file

### test_exact_matches.py

Tests for `pfruleslawyer.search.vector_store` exact matching:

- `TestLongestNameWins` - A title or subheading occurring only inside a longer matched name gets no credit; separate occurrences and keywords still count
- `TestPreferMatchedSubheadingPassage` - `_prefer_matched_subheading_passages()` swaps a result's best passage to the one under a subheading the query matched, with a mocked ChromaDB collection

### test_preprocess_sections.py

Tests for `pfruleslawyer.preprocessing.processor`:

- `TestGetSourceName` - Source name generation from file paths (mapped names, category templates, fallbacks)
- `TestStripFeatSuffix` - Feat type suffix removal: (Combat), (Combat, Style), (Achievement), etc.
- `TestStripAbilityTypeSuffix` - Ability type suffix removal: (Ex), (Su), (Sp)

### test_monsters.py

Tests for `pfruleslawyer.preprocessing.monsters`, `preprocessing.filters` and the content filters in `preprocessing.from_db`:

- `TestHasStatblock` / `TestParseStatblockHeader` - Statblock detection and the name/CR/type-line header in each format d20pfsrd uses (one line, split lines, parenthesized CR, sub-heading with anchor id, table row, crammed table cell, mythic rank)
- `TestNameHelpers` / `TestTitleAndAliases` - Parenthetical splitting, comma flips, alternate-name vs qualifier decisions (with a stand-in for `Lemmatizer.is_known_word`), and the resulting title and aliases
- `TestProcessMarkdownMonster` - The one-section manifest: statblock name as title, H1 as anchor, description with CR and type, H1 fallback, rejection of pages without a statblock
- `TestThirdPartyDetection` - Paizo vs non-Paizo copyright blocks, sidebar text ignored, last marker wins over a TOC entry, no block means first-party, "3pp" in title or breadcrumb
- `TestContentFilters` / `TestBestiaryExcludes` - `first_party_only`, `require_statblock`, fail-closed on a missing page, and the `*/templates/*` and `*/summoned-creature-*/` excludes

### test_lemmatizer.py

Tests for `pfruleslawyer.search.lemmatizer` (loads the spaCy model, no index needed):

- `TestMarkdownEscapes` - Escaped markdown (`\*`) in titles no longer drops the preceding word
- `TestKnownWordsUseSpacyLemma` - Known words keep spaCy's lemma, so divine/divination stay distinct while grappled/grapple collapse
- `TestUnknownWordsFallBackToStemmer` - Domain terms (polymorph, spellcaster, cantrip) are stemmed consistently
- `TestQueryVsTitleAgreement` - Query text and indexed titles normalize to the same keys

### test_passages.py

Tests for `pfruleslawyer.search.vector_store.split_into_passages`:

- `TestHeadingBoundaries` - Splits at headings, records the heading, merges short lead-ins forward
- `TestSizeLimits` - Paragraph and long-line splitting under the size cap, no text lost

### test_splitter.py

Tests for `pfruleslawyer.preprocessing.splitter` and `extraction.extractor`:

- `TestSplitting` - Oversized sections replaced by children without text loss, tiny siblings merged, existing children kept, definition lists left whole, duplicate heading text resolved by id
- `TestExtractorEndHeading` - `end_at_heading` spans sibling headings; without it extraction stops at the next sibling

### test_reranker.py

Tests for `pfruleslawyer.search.reranker`:

- `TestExtractScoresFromResponse` - LLM response parsing (JSON, regex fallback, clamping)
- `TestFormatDocForLlm` - Document formatting for LLM prompt
- `TestRerankWithLlm` - LLM reranking with mocked Anthropic client
- `TestComputeCombinedScores` - Score normalization (sigmoid for cross-encoder logits, fixed range for LLM) and weighted combination
- `TestRerankDispatch` - Dispatch logic between LLM and cross-encoder, including scoring against the original question
- `TestRerankerModelRegistry` - Model registry validation
- `TestRerankWithJev` - Jev reranking with a mocked TypeSafe client (max of the two question nouls as score, neutral on failure, identity normalization, ms-marco fallback without an API key)
- `TestBuildJevState` - The state object sent to Jev (question, search_query, candidate fields, passage truncation)

## Running

```bash
poetry run pytest tests/unit/ -v
```

## Adding Unit Tests

Place tests here when:
- Testing pure functions with no external dependencies
- Testing data transformations or parsing logic
- Tests can run without database or vector index
