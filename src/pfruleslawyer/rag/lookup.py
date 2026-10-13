"""Lookup mode: the search results themselves, with snippets, and no judge.

For readers who want a fast link to the relevant rules and will make the
ruling themselves. Runs the same retrieval and reranking as a ruling, then
attaches a display snippet to each section (see
``pfruleslawyer.search.snippets``) instead of sending the sections to the
model.
"""

from __future__ import annotations

import sys
import time

import anthropic

from pfruleslawyer.rag.rules_lawyer import Colors, source_from_result
from pfruleslawyer.search import RulesVectorStore
from pfruleslawyer.search.extractive import EXTRACT_PASSAGE_CHARS, Extraction, extract_quotes
from pfruleslawyer.search.snippets import (
    Scorer,
    apply_quotes,
    clean_text,
    drop_leading_heading,
    query_lemmas,
    select_snippets,
)

# A result is "primary" (shown expanded) when its score is at least this
# fraction of the top score. At least one and at most PRIMARY_MAX are primary.
PRIMARY_RATIO = 0.6
PRIMARY_MAX = 4


def result_score(result: dict) -> float:
    """The score a result was ranked by: combined with the reranker when it ran."""
    return float(result.get("combined_score", result.get("score", 0.0)))


def mark_primary(scores: list[float], ratio: float = PRIMARY_RATIO, cap: int = PRIMARY_MAX) -> list[bool]:
    """Which ranked results to show expanded, by the score gap to the top."""
    if not scores:
        return []
    top = scores[0]
    flags = []
    for i, score in enumerate(scores):
        flags.append(i == 0 or (i < cap and top > 0 and score >= ratio * top))
    return flags


def lookup_record(result: dict, snippet: dict, n: int, primary: bool) -> dict:
    """The record the UI and CLI show for one result."""
    snippet = {k: v for k, v in snippet.items() if k != "source_text"}
    linked = dict(result)
    # Deep-link to the heading the snippet sits under, not the retrieval's passage
    linked["best_passage_heading"] = snippet.get("heading")
    record = source_from_result(linked, n=n)
    record.update({
        "category": result.get("category"),
        "description": result.get("description") or "",
        "score": round(result_score(result), 4),
        "primary": primary,
        "snippet": snippet,
        "jev_answers": result.get("jev_answers"),
        "jev_defines": result.get("jev_defines"),
    })
    return record


def extract_for_primary(
    question: str,
    results: list[dict],
    snippets: list[dict],
    flags: list[bool],
    client: anthropic.Anthropic | None = None,
) -> Extraction:
    """Replace the primary results' snippets with Haiku's verbatim quotes, in place.

    Only the results shown expanded are sent (at most ``PRIMARY_MAX``). A
    section that fits in ``EXTRACT_PASSAGE_CHARS`` is sent whole, so the
    quote can come from any part of it (a spell's main effect rather than
    the passage the cross-encoder picked); a longer section sends the
    cleaned passage its heuristic snippet was cut from. A result the model
    found no quote in keeps its heuristic snippet.
    """
    indices = [i for i, primary in enumerate(flags) if primary and snippets[i].get("source_text")]
    passages = []
    widened: set[int] = set()
    for i in indices:
        heading = snippets[i].get("heading")
        source = snippets[i]["source_text"]
        content = results[i].get("content") or ""
        if content and not snippets[i].get("whole_section"):
            whole = clean_text(drop_leading_heading(content, [results[i].get("title")]))
            if len(whole) <= EXTRACT_PASSAGE_CHARS and whole != source:
                source, heading = whole, None
                snippets[i]["source_text"] = whole
                widened.add(i)
        label = results[i]["title"] + (f" › {heading}" if heading else "")
        passages.append((label, source))
    extraction = extract_quotes(question, passages, client=client)
    lemmas = query_lemmas(question)
    for i, spans, keys in zip(indices, extraction.spans, extraction.keys):
        quoted = apply_quotes(snippets[i], spans, lemmas, keys=keys)
        if quoted.get("extracted") and i in widened:
            quoted["heading"] = None  # the quote may come from anywhere in the section
        snippets[i] = quoted
    return extraction


def lookup_rules(
    question: str,
    n_results: int = 7,
    rerank: bool = True,
    reranker_model: str | None = None,
    store: RulesVectorStore | None = None,
    scorer: Scorer | None = None,
    extractive: bool = False,
    client: anthropic.Anthropic | None = None,
    verbose: bool = False,
) -> list[dict]:
    """Search the rules and return the ranked sections with snippets.

    Each record is a source record (``source_from_result``) plus
    ``category``, ``description``, ``score``, ``primary`` (show expanded),
    ``snippet`` and the Jev probabilities when that reranker ran.

    With ``extractive=True`` the primary results' snippets are verbatim
    quotes chosen by Claude Haiku (``search.extractive``); the model call
    adds roughly half a second. ``client`` overrides the Anthropic client
    (tests pass a fake).
    """
    store = store or RulesVectorStore()
    start = time.perf_counter()
    results = store.query(
        question, n_results=n_results, rerank=rerank, reranker_model=reranker_model, original_query=question
    )
    search_ms = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    snippets = select_snippets(question, results, scorer=scorer)
    snippet_ms = (time.perf_counter() - start) * 1000
    flags = mark_primary([result_score(r) for r in results])
    extract_note = ""
    if extractive and results:
        start = time.perf_counter()
        extraction = extract_for_primary(question, results, snippets, flags, client=client)
        extract_ms = (time.perf_counter() - start) * 1000
        quoted = sum(1 for s in snippets if s.get("extracted"))
        extract_note = (f", extraction failed after {extract_ms:.0f}ms" if extraction.failed
                        else f", quotes {extract_ms:.0f}ms ({quoted} quoted, ${extraction.cost_usd:.4f})")
    if verbose:
        print(f"{Colors.DIM}[Lookup] search {search_ms:.0f}ms, snippets {snippet_ms:.0f}ms{extract_note}, "
              f"{len(results)} sections{Colors.RESET}", file=sys.stderr)
    return [
        lookup_record(result, snippet, n, primary)
        for n, (result, snippet, primary) in enumerate(zip(results, snippets, flags), 1)
    ]


def format_lookup(records: list[dict], color: bool = True) -> str:
    """Plain-text rendering of lookup results for the CLI."""
    bold, dim, reset = (Colors.BOLD, Colors.DIM, Colors.RESET) if color else ("", "", "")
    out: list[str] = []
    for record in records:
        snippet = record["snippet"]
        crumb = record["title"] + (f" › {snippet['heading']}" if snippet.get("heading") else "")
        out.append(f"{bold}{record['n']}. {crumb}{reset} {dim}({record['name']}){reset}")
        out.append(f"   {dim}{record['url']}{reset}")
        if record["primary"] and snippet["text"]:
            if snippet.get("extracted"):
                out.append(f"   {dim}quoted:{reset}")
            text = snippet["text"]
            if snippet["truncated_start"]:
                text = "…" + text
            if snippet["truncated_end"]:
                text = text + "…"
            for line in text.splitlines():
                out.append(f"   {line}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def lookup_interactive(
    n_results: int = 7,
    rerank: bool = True,
    reranker_model: str | None = None,
    extractive: bool = False,
    verbose: bool = False,
) -> None:
    """REPL that prints lookup results for each question."""
    print("Pathfinder 1e Rules Lookup")
    print("Each question returns the matching rules sections with the relevant passage,")
    if extractive:
        print("quoted verbatim by Claude Haiku,")
    print("no ruling. Type 'quit' or 'exit' to stop.\n")
    store = RulesVectorStore()
    store.warmup()
    while True:
        try:
            question = input("Lookup: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break
        if not question:
            continue
        if question.lower() in ("quit", "exit", "q"):
            print("Goodbye!")
            break
        try:
            records = lookup_rules(
                question, n_results=n_results, rerank=rerank, reranker_model=reranker_model,
                store=store, extractive=extractive, verbose=verbose,
            )
            print()
            print(format_lookup(records))
        except Exception as e:
            print(f"{Colors.RED}Error: {e}{Colors.RESET}\n", file=sys.stderr)
