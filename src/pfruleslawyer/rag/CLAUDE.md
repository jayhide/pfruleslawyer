# RAG Module

Retrieval-Augmented Generation for answering rules questions.

## Files

- `rules_lawyer.py` - Core Q&A logic with tool use
- `lookup.py` - Lookup mode: the search results with snippets, no judge

## Key Functions

### answer_rules_question()
Main entry point for asking rules questions. Returns a `RulesAnswer` with the
answer `text` (containing inline `[Sn]` citation markers), `citations` (the
sources those markers name, in order of first citation) and `sources` (every
section the judge received, in number order). `ask_rules_question()` takes the
same arguments and returns just the text.

```python
answer = answer_rules_question(
    "How does grappling work?",
    n_results=7,      # Sections to retrieve
    model="sonnet",   # or "opus" - aliases map to MODEL_IDS (claude-sonnet-5-5 / claude-opus-5-5)
    verbose=False,    # Print debug info
    rerank=True,      # Use cross-encoder
    use_tools=True,   # Allow follow-up searches
    timing=False,     # Show timing breakdown
    store=None,       # Reuse a RulesVectorStore across questions (interactive_mode and the web server do)
)
```

Pass `conversation=answer.conversation` to ask a follow-up (see below).

### interactive_mode()
REPL for continuous Q&A sessions. After a ruling, further questions are
follow-ups in the same conversation (the prompt changes to `Follow-up:`);
`new` starts a fresh one.

## Follow-up questions

A `RulesAnswer` carries a `Conversation`: the API message history so far
(`messages`, JSON-serializable dicts ending with the judge's answer) and the
registry's source records (`sources`). Passing it back as `conversation=` to
`answer_rules_question()` asks the next question as a follow-up:

- `start_followup()` rebuilds the `SourceRegistry` from the records
  (`SourceRegistry.from_sources()`), so earlier sections keep their numbers
  and `registry.ids` seeds the search deduplication, then appends the
  question with `FOLLOWUP_PROMPT_TEMPLATE`.
- **No initial search is run.** A follow-up like "what if the target is
  flying?" is a poor standalone query; the judge already holds the sections
  behind its ruling and calls `search_rules`/`follow_link` itself when the
  follow-up needs more (the system prompt says so). New sections are numbered
  after the old ones and the answer can cite either.
- The tool-call budget (5) is per question, not per conversation.
- Nothing is kept server-side; the caller holds the conversation. The history
  is append-only and assistant turns are stored as the SDK's own content
  blocks via `content_to_dicts()`, because signed thinking blocks must go back
  to the API unchanged. A turn cut off at the tool-call limit is closed with
  `tool_limit_results()` so every `tool_use` has a `tool_result` and the
  history stays valid for the next question.
- Each follow-up re-sends the whole history, so input tokens grow with the
  conversation (a second question with three searches ran ~42k input tokens
  against ~18k for the first). Prompt caching would cut this but needs a newer
  SDK than the pinned `anthropic<1.0` for the top-level `cache_control`.

## Lookup mode

`lookup_rules(question, n_results=7, rerank=True, reranker_model=None, store=None)` runs the same `store.query()` as a ruling's initial search and returns the ranked sections directly, with no model call. Each record is a source record (`source_from_result`, so the `url` deep-links to the heading the snippet sits under) plus `category`, `description`, `score` (the combined rerank score the result was ranked by), `primary`, `snippet` (see `search/CLAUDE.md`, "Snippets") and `jev_answers`/`jev_defines` when the Jev reranker ran. The UI uses the Jev pair to label a result "answers the question" or "defines a term".

`primary` marks the results shown expanded: the top result always, then any within `PRIMARY_RATIO` (0.6) of the top score, up to `PRIMARY_MAX` (4). A confident title hit stands alone; a vague question expands several. The rest show their snippet on request.

Latency is the search (about 0.3-0.6s) plus snippet selection (about 0.1s). `format_lookup()` renders records for the CLI (`pfrules --lookup`); `lookup_interactive()` is the REPL. There is no conversation: a follow-up in lookup mode is just another query.

**Extractive quotes (`extractive=True`).** `extract_for_primary()` sends the primary results to Claude Haiku through `search.extractive` (see `search/CLAUDE.md`, "Extractive tier") and replaces their snippets with the verified verbatim quotes it returns; a result the model found nothing in keeps its heuristic snippet, and a failed call leaves every snippet as it was. A section that fits in `EXTRACT_PASSAGE_CHARS` (2,000 chars cleaned) is sent whole, so the quote can come from any part of it (the Freedom of Movement spell quotes its main effect rather than the underwater paragraph the cross-encoder picked); the snippet's `heading` is then cleared because the quote may sit under any sub-heading. Longer sections send the passage their snippet was cut from. Snippets carry `extracted: True` when quoted, the CLI prints `quoted:` above them, and verbose mode reports the call's time, how many results were quoted, and its cost. `client=` overrides the Anthropic client for tests. Adds about 1s; off by default (`pfrules --lookup --extract`, `extractive` in `/api/lookup`, "Quote with Haiku" in the web settings).

## Tools

The model has access to two tools:
- `search_rules` - Search for additional rules sections
- `follow_link` - Follow URLs in rules text (supports fragments)

## What the judge receives

`format_context()` and `format_followed_section()` (the `follow_link` result) both go through `format_section_for_judge()`:

- Whole sections, headed `# SOURCE n: Title (from Source)`, with a `*Most relevant subsection: ...*` line when the matching passage sits under a sub-heading of a long section.
- **Numbering is per question, not per call.** A `SourceRegistry` assigns each section its number the first time it is delivered, whether in the initial search, a `search_rules` result or a `follow_link` result, and a re-delivered section keeps its number. Callers that pass no registry (tests, ad-hoc use) get numbering from 1 within that call.
- **Link tables are compacted.** A section over 20,000 characters that shrinks by at least half when its link URLs are removed is a reference list (the 173k "Complete List of Paizo Wondrous Items", slot tables, the exotic weapons table), not prose. It is delivered with every row and all lead-in text but without URLs, plus a note saying the named items can be fetched by exact name with `search_rules`. Wondrous item and weapon pages are indexed title-only for exactly that. Long prose (e.g. a 51k talent list) is never compacted.

## Citations

The system prompt tells the judge to cite the sections its ruling relies on with `[S2]` or `[S2, S5]` markers placed right after the claim, using the `SOURCE n` number, and not to append a source list. After the final turn, `extract_citations(text, registry)` resolves the markers (`cited_numbers()` parses `[S3]`, `[S2, S5]`, `[S2,S5]`) to source records in order of first citation; numbers the judge never received are dropped.

A source record (`source_from_result()`) is `{n, id, title, name, url, page, heading}`. `url` deep-links to the section on d20pfsrd.com: the scraper keeps each heading's `<span id>` as `{#anchor}` on the markdown heading (`section_anchor()` reads it), and those ids are present on the live pages for real headings. Headings synthesized by the modification layer (`transform_traits_to_headings` on race pages) get anchors the live page lacks; the browser then ignores the fragment and opens the top of the page, so the link still lands on the right page. Sections without a heading anchor (most single-section pages, e.g. spells and feats) link to the page. When the retrieval matched a sub-heading (`best_passage_heading`), the link goes to that sub-heading's anchor and `heading` names it. `page` is the bare page URL.

The CLI prints `format_citations()` (a `Sources cited:` list with links) after the answer. The web UI renders the markers as superscript links and lists the cited sections above the full retrieved list.

## Flow

1. Initial vector search for relevant sections (skipped for a follow-up, which restores the earlier conversation instead)
2. Format context and send to Claude
3. Model can issue tool calls for more information
4. Loop until model responds without tool use (max 5 calls)
5. Print a `[Cost]` line to stderr with total tokens and USD across all model calls, priced from `MODEL_PRICING` (the LLM reranker's Haiku call is not included)
