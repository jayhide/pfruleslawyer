# Unit Tests

Fast unit tests that don't require external resources (database, vector store, API calls).

## Files

- `test_disambiguation.py` - Tests for title disambiguation in vector store
- `test_preprocess_sections.py` - Tests for source name generation and suffix stripping
- `test_config_entries.py` - Tests for the `depth` entry option, `template_options()`, and template-mode title shaping (suffix, parenthetical, footnote, aliases)
- `test_lemmatizer.py` - Tests for lemmatizer normalization (markdown escapes, known-word lemmas, stemmer fallback)
- `test_passages.py` - Tests for `split_into_passages()` (heading boundaries, forward merging, size limits)
- `test_splitter.py` - Tests for deterministic manifest splitting and extractor end-heading/id matching
- `test_link_tables.py` - Tests for compact delivery of link-heavy reference sections
- `test_resolve_link.py` - Tests for `resolve_link()` (old-style fragments, moved and repeated-segment URLs, core class links served by the unchained page, section lists) and how `follow_link` results and errors are rendered for the judge
- `test_reranker.py` - Tests for reranker module (LLM, Jev, and cross-encoder)
- `test_rules_lawyer_dedup.py` - Tests for search result deduplication
- `test_citations.py` - Tests for source numbering (`SourceRegistry`), `[Sn]` marker parsing, citation resolution and d20pfsrd deep-link anchors
- `test_conversation.py` - Tests for follow-up questions: registry restore, follow-up history, and `answer_rules_question()` with a fake Anthropic client
- `test_benchmark.py` - Tests for `cli.benchmark` case matching and pass/fail evaluation
- `test_answer_benchmark.py` - Tests for `cli.answer_benchmark`: question selection, grader reply parsing, grading with a fake client, scoring, summary and comparison reports
- `test_monsters.py` - Tests for bestiary statblock parsing, monster titles/aliases, third-party detection and the entry content filters
- `test_snippets.py` - Tests for lookup-mode snippet selection (`search.snippets`)
- `test_lookup.py` - Tests for `rag.lookup` with a fake store and a stub passage scorer
- `test_extractive.py` - Tests for the Haiku quote tier (`search.extractive`, `snippets.apply_quotes`, `lookup_rules(extractive=True)`) with a fake Anthropic client
- `test_streaming.py` - The web streaming loop at the tool-call limit, against a fake `AsyncAnthropic` stream: the sixth tool call is refused, its `tool_use` blocks are closed, the judge gets a final turn without tools, and the stream ends in `done` rather than `error`
- `test_web_guardrails.py` - Tests for the web server's Cloudflare Access verification (RSA test keys, wrong audience/issuer/expiry/signature, header and cookie, 503 on key fetch failure), limits (model allowlist, question and conversation caps, sliding-window rate limiter, daily budget, verbose override, judge semaphore), request checks (body size from `Content-Length`, JSON content type, `Sec-Fetch-Site: cross-site`, chunked without length, auth checked first), static file containment (`//etc/passwd` and `..` paths via raw ASGI calls) and the SQLite usage log, against `create_app()` with a fake `cite_rules`; `/api/build` with a fake `build_character` (survey, builds, legality, `build` usage mode, judge guardrails)
- `test_options.py` - Tests for the options index without an index: facet parsing (`option_facets`: feat effect text and prerequisites, spell levels by class and unlock level, item price and slot, archetype class from URL, racial trait race, class feature title cleanup, trait type and race), the feat prerequisite graph, `where_clause()` filters (class filters keep open-to-all options, chained classes include the unchained, unknown levels pass), flattened metadata and rows
- `test_builder.py` - Tests for builder mode (`rag.builder`) with a fake options index and client: the feat legality check (order, same-level order, "or" alternatives, BAB/rank minimums, unknown feats, `ignores_prereqs`), builds JSON parsing, the `get_option`/`search_options` handlers and source numbering, `cache_marked()`, and `build_character()` end to end (no initial search, builder tools sent, cache breakpoint, calls-left note, the limit turn keeping tools with `tool_choice: none`)
- `test_cite.py` - Tests for cite mode (`rag.cite`): citations JSON parsing, quote verification against section text, grouping and deep links, follow-ups, with a fake Anthropic client

## Test Coverage

### test_snippets.py

Tests for `pfruleslawyer.search.snippets` (loads the spaCy model; the cross-encoder is replaced by a stub `scorer`):

- `TestCleanText` / `TestDropLeadingHeading` - Plain-text cleaning and dropping the heading line that names the section or sub-heading (prefix match either way)
- `TestLinkSoup` - Table-of-contents and link-list passages are not snippet candidates
- `TestQueryTermsAndHighlights` - Content-word lemmas of the query, short rules terms kept, highlight spans match inflections by lemma
- `TestSentenceWindow` - Sentence splitting; the window covers the most query terms, ties go to the earliest run, no match shows the head, an overlong sentence cuts at a word
- `TestWidenToParagraph` - A mid-paragraph passage extends back to its paragraph start; passages at a paragraph start or under a heading do not
- `TestChoosePassages` - Short sections are not scored; the best-scoring passage wins; the scorer sees title and heading; results past the rescore limit and scorer failures keep the retrieval passage
- `TestBuildSnippet` / `TestSelectSnippets` - Whole short sections, truncated long passages, no breadcrumb for the section's own heading, description fallback without content

### test_extractive.py

Tests for `pfruleslawyer.search.extractive` and the extractive path in `rag.lookup`, with a `FakeClient` standing in for `anthropic.Anthropic`:

- `TestLocateQuote` - Exact quotes, whitespace and curly-quote differences tolerated, paraphrases and overlong quotes rejected
- `TestParseQuotes` - `{"quote", "key"}` objects and plain strings, JSON with prose around it, missing passages, blank keys, the two-quote cap, no JSON raises
- `TestExtractQuotes` - Verified spans per passage, the key phrase located inside its quote, a key outside the quote dropped while the quote is kept, request shape (model, numbered passages, low effort), API errors and refusals fail closed, overlapping quotes deduplicated
- `TestApplyQuotes` - Quotes replace the snippet text with truncation flags; two quotes join with an ellipsis; key phrases become `answer` highlights mapped across the joined text (including a stripped leading space); a quote without a key falls back to term highlights
- `TestLookupExtractive` - Only primary results are sent and quoted, the key phrase reaches the record as an `answer` highlight, a failed call keeps heuristic snippets, a section that fits is sent whole and loses its sub-heading

### test_cite.py

Tests for `pfruleslawyer.rag.cite` (reuses the fake client and response helpers from `test_conversation.py`):

- `TestParseCitations` - The last citations object wins over reasoning text; fields coerced, junk entries skipped, the `source: 0` not-found entry kept; no object is None
- `TestSectionBlocks` - The section's own heading is not a sub-heading; text without headings; lead-in text before the first sub-heading
- `TestVerifyQuote` - Verbatim quote with its sub-heading; markdown (italics, links) in the quote tolerated; an ellipsis splits the quote into pieces verified separately; paraphrases, a failed piece and empty quotes rejected; `display_text` strips italics but not arithmetic
- `TestCiteRules` - Cite prompts are sent; non-verbatim and never-delivered sources are dropped and counted; quotes grouped by source with per-quote and per-record deep links; sections found by `search_rules` can be quoted; a follow-up fetches text for restored sections from the store; a final message without JSON is reported, not raised
- `TestFormatCite` - CLI rendering of labels, quotes, links, not-found notes and the dropped count

### test_lookup.py

Tests for `pfruleslawyer.rag.lookup`:

- `TestMarkPrimary` - Top result always primary, score-gap ratio, cap
- `TestLookupRules` - Records carry source fields, snippet, Jev probabilities and `primary`; the deep link follows the snippet's heading
- `TestFormatLookup` - CLI rendering prints snippets for primary results only

### test_conversation.py

Tests for follow-up questions in `pfruleslawyer.rag.rules_lawyer`:

- `TestSourceRegistryRestore` - `SourceRegistry.from_sources()` continues numbering, keeps numbers of known sections, exposes `ids`, rejects out-of-order records
- `TestStartFollowup` - Follow-up prompt appended after the prior history without mutating it; `tool_limit_results()` closes every tool_use
- `TestAnswerConversation` - With a fake client and store: the first answer returns a serializable conversation; a follow-up skips the initial search, sends the full history, numbers new sections after old ones, resolves citations across both questions; a turn cut off at the tool-call limit closes its tool calls and gets one final turn without tools

### test_disambiguation.py

Tests for `pfruleslawyer.search.vector_store` disambiguation:

- `TestDisambiguationRules` - Negative context detection suppressing title matches (e.g., "medium armor" query should not match "Medium" archetype)
- `TestDisambiguationConfigLoading` - Loading disambiguation_rules from config file

### test_exact_matches.py

Tests for `pfruleslawyer.search.vector_store` exact matching:

- `TestLongestNameWins` - A title or subheading occurring only inside a longer matched name gets no credit; separate occurrences and keywords still count
- `TestPreferMatchedSubheadingPassage` - `_prefer_matched_subheading_passages()` swaps a result's best passage to the one under a subheading the query matched, with a mocked ChromaDB collection

### test_config_entries.py

Tests for `pfruleslawyer.preprocessing.from_db` entry resolution and `processor.process_markdown_template`:

- `TestDepth` - `url_depth_below()` counts segments below the pattern base; `depth: 1` takes the domains and `depth: 2` the subdomains; without `depth` a glob matches every level
- `TestTemplateOptions` - Only the template title keys are picked out of an entry
- `TestTitleHelpers` - Qualified ability tags "(Ex; Samsaran)", trailing parentheticals, footnote asterisks, suffix added once
- `TestTemplateManifest` - Bare names get the suffix and aliases, the parenthetical goes before the suffix, an alias equal to or extending the title is dropped, default behaviour unchanged
- `TestUnmatchedEntryUrls` - Exact `url`/`urls` that differ from the cached URL in case or trailing slash are reported
- `TestNamedItemTitles` - Named magic items: comma-inverted names flipped and type tags dropped, variants collapse to the bare name but keep the H1 as a key, metamagic rods named by their feat with aliases and no bare-feat key
- `TestConfigConsistency` - Reads the real `config/preprocess_config.yaml`: every template-mode category has weights, the item categories are title-only and have description templates, and artifacts, relics and legacy items are not indexed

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
- An autouse fixture drops the mocked `Reranker` singletons after each test; without it the lookup integration tests inherited a MagicMock ms-marco model when the suites ran together

## Running

```bash
poetry run pytest tests/unit/ -v
```

## Adding Unit Tests

Place tests here when:
- Testing pure functions with no external dependencies
- Testing data transformations or parsing logic
- Tests can run without database or vector index
