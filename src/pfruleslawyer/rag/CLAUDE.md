# RAG Module

Retrieval-Augmented Generation for answering rules questions.

## Files

- `rules_lawyer.py` - Core Q&A logic with tool use

## Key Functions

### ask_rules_question()
Main entry point for asking rules questions.

```python
answer = ask_rules_question(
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

`format_context()` and the `follow_link` result both go through `format_section_for_judge()`:

- Whole sections, headed `# SOURCE n: Title (from Source)`, with a `*Most relevant subsection: ...*` line when the matching passage sits under a sub-heading of a long section.
- **Link tables are compacted.** A section over 20,000 characters that shrinks by at least half when its link URLs are removed is a reference list (the 173k "Complete List of Paizo Wondrous Items", slot tables, the exotic weapons table), not prose. It is delivered with every row and all lead-in text but without URLs, plus a note saying the named items can be fetched by exact name with `search_rules`. Wondrous item and weapon pages are indexed title-only for exactly that. Long prose (e.g. a 51k talent list) is never compacted.

## Flow

1. Initial vector search for relevant sections
2. Format context and send to Claude
3. Model can issue tool calls for more information
4. Loop until model responds without tool use (max 5 calls)
5. Print a `[Cost]` line to stderr with total tokens and USD across all model calls, priced from `MODEL_PRICING` (the LLM reranker's Haiku call is not included)
