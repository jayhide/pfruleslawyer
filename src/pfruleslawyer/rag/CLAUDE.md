# RAG Module

Retrieval-Augmented Generation for answering rules questions.

## Files

- `rules_lawyer.py` - Core Q&A logic with tool use
- `lookup.py` - Lookup mode: the search results with snippets, no judge
- `cite.py` - Cite mode: the judge's research (searches, links) returned as verified verbatim quotations, no ruling
- `builder.py` - Builder mode: the character options that serve a goal, surveyed with citations, plus proposed builds checked for feat legality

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
    model="sonnet",   # or "opus" / "haiku" - aliases map to MODEL_IDS (claude-sonnet-5-5 / claude-opus-5-5 / claude-haiku-5-5)
    verbose=False,    # Print debug info
    rerank=True,      # Use cross-encoder
    use_tools=True,   # Allow follow-up searches
    timing=False,     # Show timing breakdown
    store=None,       # Reuse a RulesVectorStore across questions (interactive_mode and the web server do)
)
```

Pass `conversation=answer.conversation` to ask a follow-up (see below). `system_prompt`, `prompt_template` and `followup_template` override the judge's instructions (cite mode runs the same loop with its own); `client` overrides the Anthropic client (tests pass a fake). The returned `RulesAnswer` also carries the `registry` (numbering and the delivered section text, see below), `cost_usd` (all model calls behind the answer, from `total_cost()`, None for an unpriced model), `tokens` (input/output/cache_read/cache_write totals from `count_tokens()`; the web server's usage log records them) and `tool_calls` (searches and links the judge made); the answer benchmark reports cost and tool calls.

The loop also takes `extra_tools` with `tool_handlers` (each called with the tool input and the `SourceRegistry`, returning the tool_result text; an exception becomes an `is_error` result), `max_tool_calls` (default `MAX_TOOL_CALLS`, 5), `initial_search=False` (the first prompt is `prompt_template` with an empty context), `max_tokens`, `cache_prompt` (marks the system prompt and the end of the history as prompt-cache breakpoints for each request via `cache_marked()`, without storing the markers in the history; thinking blocks cannot carry one, so the last other block gets it) and `limit_note` (see below). A `tool_use` naming an unknown tool gets an error result instead of breaking the history. Builder mode uses all of these; rulings and cite mode use none.

When the judge hits the tool-call budget (5 per question), its pending tool calls are closed with `tool_limit_results()` and it gets one final turn **without tools** to answer from the rules it already has. It used to return a canned "unable to complete" string instead, which left cite mode with nothing to parse.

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

## Cite mode

`cite_rules(question, n_results=7, model="sonnet", ...)` takes the arguments of `answer_rules_question()` and runs the same loop (initial search, `search_rules`, `follow_link`, follow-ups via `conversation=`) under `CITE_SYSTEM_PROMPT`, which asks the model for the *evidence* instead of a ruling: its final message is `{"citations": [{"source": n, "quote": "...", "key": "...", "about": "..."}, ...]}`, ordered by how directly each quote bears on the question (deciding rule, then rules it depends on, then definitions), with `key` the phrase inside the quote that the question turns on (shown in bold) and `about` a label of at most ten words that may not state a conclusion. A `{"source": 0, "about": "no rule found for: ..."}` entry reports what the rules do not cover. The reader makes the ruling; this sits between lookup mode (no searches, so a question whose answer is spread over several rules or turns on an undefined term gets only the initial results) and a ruling.

`parse_citations()` takes the last citations object in the final text (the model may reason first; JSON is decoded with `strict=False` so a quote copied with a literal newline still parses). When the final message holds no citations object at all, `cite_rules()` sends one more tool-less turn (`CITE_REPAIR_PROMPT`, through the follow-up path) asking for the JSON alone, and verifies its quotes against the first turn's registry text; only if that also fails is the result `unparsed`. On the October 2026 baseline 3 of 77 questions came back with no JSON although every needed section had been delivered, so this repair is worth its one extra call. Every quote is then checked with `verify_quote()` against the delivered section text (`SourceRegistry.content(n)`, or `store.section_content(id)` for a section restored from an earlier conversation): the quote and the section are both cleaned (`snippets.clean_text`, plus italic markers stripped by `display_text()`), and the quote must be a substring, whitespace and curly quotes aside (`extractive.locate_quote`, cap `CITE_MAX_QUOTE_CHARS` 1,200). A quote with ellipses is checked piece by piece and shown with the pieces joined by `…`. Anything else is dropped and counted in `dropped`; the user reads only rules text. A quote whose text is just one of the section's sub-headings is also dropped (the whole-section fallback would otherwise accept it), and a quote whose normalized text repeats an earlier one is skipped silently (the same FAQ paragraph is often indexed both on its own and inside the rules page). `CITE_MAX_QUOTES` caps the list at 8. `section_blocks()` splits the section at its headings so each quote knows the sub-heading it sits under, and its `url` deep-links there (`section_anchor`). The `key` phrase is located inside the verified quote text with `locate_key()` (verbatim, whitespace aside, and shorter than the quote) and kept as a `[start, end]` span; a key that is not in the quote is silently dropped, the quote stays.

`CiteResult` has `citations` (source records grouped in order of first citation, each with `quotes: [{text, key, about, heading, url}]`; the record's own `url`/`heading` are its first quote's), `missing`, `dropped`, `unparsed` (no citations JSON at all; `raw` keeps the final text), `sources`, `conversation`, `cost_usd`, `tokens` (summed over the repair turn too) and `tool_calls`. `format_cite()` renders it for the CLI (`pfrules --cite`): the key span is printed in bold on a terminal and wrapped in `**` otherwise (`mark_key()`); the web UI renders it as a highlighted `<strong>`. `cite_interactive()` is the REPL with follow-ups.

`pfrules-answer-bench --mode cite` grades cite output on the community questions: whether a reader could reconstruct the accepted answer from the quotes alone, whether the deciding quote is first, and whether the bold spans mark the decisive words (see `cli/CLAUDE.md`).

The system prompt was rewritten on 2026-10-22 after a review of the baseline `pfrules-answer-bench --mode cite` run (see `docs/cite-mode-review-2026-10.md`): it now asks the model to write the one-sentence answer to itself and lead with the passage behind it (wherever it lives, since a general rule or FAQ usually decides a question more directly than the named ability's own text), to interleave sources rather than group by section, to keep to three to six quotes, to quote the resolving sentence rather than the one that restates the question, to search by name for anything the question names and once for the interaction itself (FAQs are indexed under their question text), and to add a `source: 0` note when the quoted rules conflict. The rewritten prompt has not yet been measured: the API usage limit was reached before the second run.

Measured on the hard benchmark questions (Oct 2026, before the rewrite): Sonnet makes 1-2 follow-up searches and returns 5-7 verified quotes from 3-5 sections in 8-13s for $0.02-0.06, with no quote dropped as non-verbatim. Haiku is about 40x cheaper (7s, $0.0014) but skipped the searches and missed the Pinned and Concentration rules on "Can I cast a spell while grappled?", so Sonnet stays the default. A follow-up ("what if the healer casts heal instead?") searched for the new terms and quoted them under continued numbering.

## Builder mode

`build_character(goal, model="sonnet", store=None, options=None, conversation=None, level=None, ...)` (`builder.py`) takes a character goal in plain words ("a PC who specializes in sniping") and returns a `BuildAnswer`: `text` (the survey markdown, with `[Sn]` citations), `builds` (parsed from the answer's final ```json block), `citations`, `sources`, `conversation` (pass back to revise: "make it a halfling", "take it to 20"), `cost_usd`, `tokens`, `tool_calls`, `raw` and `builds_unparsed`. It is the judge's loop under `BUILDER_SYSTEM_PROMPT` with no initial rules search, a budget of `BUILDER_MAX_TOOL_CALLS` (20; 15 was binding on the first benchmark run), `BUILDER_MAX_TOKENS` (16,000), prompt caching on, and three more tools over the options index (`search/options.py`, see `search/CLAUDE.md`, "Options index"):

- `search_options(query, kind?, classes?, max_level?, race?, n?)`: options by what they do, as compact rows (`format_row`; 30 by default, 40 at most; each row's summary leads with the Benefit, see `search/CLAUDE.md`, "Row summary"); rows the model has already read are marked. Rows are not sources.
- `get_option(names[], kind?)`: up to ten options by exact name; each is delivered whole as `# SOURCE n:` and registered, so the survey can cite it. Same-named variants (the two Paizo "Sniping" abilities) come up to three at a time; an unknown name gets "Did you mean" suggestions.
- `feat_chain(name)`: the feat's prerequisite tree and the feats two steps down from it.
- `search_rules` and `follow_link` as in a ruling, for the mechanic behind an option.

The prompt asks the model to decompose the goal into mechanics before searching (the failure the plan's lookup baseline showed is searching for the goal word and stopping), browse one search per mechanic and then by kind, read everything it will name (never stating a prerequisite, level or bonus it did not read; an option it remembers but cannot find is not named), and plan feat order with `feat_chain`. Paizo options only; chained barbarian/monk/rogue/summoner are not in the index and the unchained versions are used. No campaign traits, mythic or prestige classes unless asked; single-class builds unless the goal is multiclassing. The answer is a survey grouped by kind (race and racial traits, traits, classes and archetypes, class features and options, feats in chain order, spells, items), one line per option with its citation, then zero to three builds as `{"builds": [...]}` in a ```json block at the end: name, summary, race, alternate racial traits, class, archetype, traits, one entry per level 1..target (12 by default) with feats (`name`, `via` when not a general feat slot, `ignores_prereqs` only when the granting feature says so), class features and choices, items, and a trade-off sentence. The builds are the model's suggestions and may judge strength; the survey is fact.

**Budget and the limit turn.** Each tool result batch ends with "[N tool call(s) left for this request]". At the limit the loop keeps the tools in the request with `tool_choice: none` (removing them changes the cached prefix, and Sonnet answered a bare tool-less turn after 15 calls with only a thinking block and no text) and appends `BUILDER_LIMIT_NOTE` asking for the final answer in the two parts.

**Legality check.** `check_build_legality(build, index)` walks the levels in order and, for each feat, checks that it is an indexed feat and that every clause of its prerequisite line is met: a feat clause by a feat taken earlier (or earlier in the same level), a BAB clause by the class's BAB at that level (`base_attack_bonus()`: full, medium or half progression by class), a character-level clause, and "Skill N ranks" by character level. A clause with "or" alternatives is met by any one of them. Clauses it cannot judge (ability scores, class features, caster level) pass. Feats marked `ignores_prereqs` are only checked for existence. `format_build_answer()` prints the survey, a level table per build with its problems (`! level 7: ...`), and the cited sources; `builder_interactive()` is the REPL.

## Tools

The model has access to two tools:
- `search_rules` - Search for additional rules sections
- `follow_link` - Follow URLs in rules text (supports fragments)

## What the judge receives

`format_context()` and `format_followed_section()` (the `follow_link` result) both go through `format_section_for_judge()`:

- Whole sections, headed `# SOURCE n: Title (from Source)`, with a `*Most relevant subsection: ...*` line when the matching passage sits under a sub-heading of a long section.
- **Numbering is per question, not per call.** A `SourceRegistry` assigns each section its number the first time it is delivered, whether in the initial search, a `search_rules` result or a `follow_link` result, and a re-delivered section keeps its number. Callers that pass no registry (tests, ad-hoc use) get numbering from 1 within that call. The registry also keeps each delivered section's text (`content(n)`) so cite mode can verify quotes; a registry restored from a conversation has none until the section is delivered again.
- **Link tables are compacted.** A section over 20,000 characters that shrinks by at least half when its link URLs are removed is a reference list (the 173k "Complete List of Paizo Wondrous Items", slot tables, the exotic weapons table), not prose. It is delivered with every row and all lead-in text but without URLs, plus a note saying the named items can be fetched by exact name with `search_rules`. Wondrous item and weapon pages are indexed title-only for exactly that. Long prose (e.g. a 51k talent list) is never compacted.

## Citations

The system prompt tells the judge to cite the sections its ruling relies on with `[S2]` or `[S2, S5]` markers placed right after the claim, using the `SOURCE n` number, and not to append a source list. After the final turn, `extract_citations(text, registry)` resolves the markers (`cited_numbers()` parses `[S3]`, `[S2, S5]`, `[S2,S5]`) to source records in order of first citation; numbers the judge never received are dropped.

A source record (`source_from_result()`) is `{n, id, title, name, url, page, heading}`. `url` deep-links to the section on d20pfsrd.com: the scraper keeps each heading's `<span id>` as `{#anchor}` on the markdown heading (`section_anchor()` reads it), and those ids are present on the live pages for real headings. Headings synthesized by the modification layer (`transform_traits_to_headings` on race pages) get anchors the live page lacks; the browser then ignores the fragment and opens the top of the page, so the link still lands on the right page. Sections without a heading anchor (most single-section pages, e.g. spells and feats) link to the page. When the retrieval matched a sub-heading (`best_passage_heading`), the link goes to that sub-heading's anchor and `heading` names it. `page` is the bare page URL.

**Scope guideline (2026-10-25).** The search often ranks a same-named ability from another creature or class right behind the one asked about (two eidolon "Frightful Presence" sections behind the universal monster rule, six other classes' "Sneak Attack" behind the rogue's, a vampire template's paralysis behind the ghoul's), and the judge used to cite them and add asides about them. The system prompt now tells it to stay with the creature, class or option the question names, never to cite or mention another version's text (not even to say its wording agrees), and not to add side notes on situations the user did not raise. The one exception, when no retrieved text covers the asker's own case, must rest on a single text with no corroborating versions; without that clause the judge hedged that the chained rogue was missing and cited the slayer and ninja in support. Checked on five questions: under the old prompt three rulings cited unrelated-class sections (dragon frightful presence, ghoul paralysis, rogue sneak attack with a bow) in both of two runs; under the final prompt none did across three to four runs each, and the two clean questions stayed clean. Unmeasured on `pfrules-answer-bench`.

The CLI prints `format_citations()` (a `Sources cited:` list with links) after the answer. The web UI renders the markers as superscript links and lists the cited sections above the full retrieved list.

## Flow

1. Initial vector search for relevant sections (skipped for a follow-up, which restores the earlier conversation instead)
2. Format context and send to Claude
3. Model can issue tool calls for more information
4. Loop until model responds without tool use (max 5 calls)
5. Print a `[Cost]` line to stderr with total tokens and USD across all model calls, priced from `MODEL_PRICING` (the LLM reranker's Haiku call is not included)
