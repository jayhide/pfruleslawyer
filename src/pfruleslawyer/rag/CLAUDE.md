# RAG Module

Retrieval-Augmented Generation for answering rules questions.

## Files

- `rules_lawyer.py` - Core Q&A logic with tool use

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

### interactive_mode()
REPL for continuous Q&A sessions.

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

1. Initial vector search for relevant sections
2. Format context and send to Claude
3. Model can issue tool calls for more information
4. Loop until model responds without tool use (max 5 calls)
5. Print a `[Cost]` line to stderr with total tokens and USD across all model calls, priced from `MODEL_PRICING` (the LLM reranker's Haiku call is not included)
