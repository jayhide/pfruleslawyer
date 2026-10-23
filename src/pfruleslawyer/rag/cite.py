"""Cite mode: the judge's research without the judge's ruling.

Lookup mode (``rag.lookup``) returns the initial search results with a
snippet each. It is fast, but a question whose answer is spread over
several rules, or that turns on a term the top results only reference,
gets no follow-up searches. Cite mode runs the full judge loop (initial
search, ``search_rules`` and ``follow_link`` tool calls) with a system
prompt that asks for the *evidence* instead of a ruling: a list of
citations, each a verbatim quotation from a delivered section with a
short label of what it covers. The reader makes the ruling.

Every quote is checked against the section text and dropped if it is not
a substring of it (whitespace, curly quotes and markdown decoration
aside), so what the user reads is rules text, never the model's words.
The ``about`` label is the model's, and is shown as a label, not as an
answer.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field

import anthropic

from pfruleslawyer.rag.rules_lawyer import (
    Colors,
    Conversation,
    RulesAnswer,
    answer_rules_question,
    section_anchor,
)
from pfruleslawyer.search import RulesVectorStore
from pfruleslawyer.search.extractive import locate_quote
from pfruleslawyer.search.snippets import clean_text

# A quote longer than this is a reprint, not a citation.
CITE_MAX_QUOTE_CHARS = 1200
CITE_MAX_QUOTES = 12

CITE_SYSTEM_PROMPT = """You are a Pathfinder 1st Edition rules researcher. You will be provided with relevant rules context for a question. Your job is NOT to answer the question: it is to find and quote the exact rules text a reader needs in order to answer it themselves.

You have two tools available:
- search_rules: Search for rules by topic when you need information not in the provided context
- follow_link: Follow a URL link in the rules text to read the linked content

Guidelines for research:
- Read the provided sections closely and work out, to yourself, what the answer turns on
- If a rule references another rule or a term without defining it (a condition, a spell, another action), use search_rules or follow_link to retrieve it, so that it can be quoted too
  - Example: if the shape change ability says it works "as with polymorph", search for "polymorph"
  - Example: if you see a link like [grappled](https://...), use follow_link to read it
- Rules are cumulative: when one rule references another, both apply, so both should be quoted
- Stop searching once you have the rules text that settles the question, or once further searches return sections already retrieved

Your final message must be a JSON object and nothing else, of the form:
{"citations": [{"source": 3, "quote": "...", "about": "..."}, ...]}

- "source" is the number from the `# SOURCE n:` heading of the section the quote comes from
- "quote" is copied from that section exactly as written, character for character: no paraphrase, no added or dropped words, no ellipses, no markdown. Copy a complete sentence or a run of consecutive sentences. Keep each quote to what bears on the question (usually one to three sentences; never a whole section)
- "about" is a label of at most ten words saying what the quote covers (for example "whether a grappled creature can cast" or "definition of the grappled condition"). It must not state a conclusion, ruling or interpretation
- Order the citations by how directly they bear on the question: the rule that decides it first, then rules it depends on, then definitions of terms
- Quote only sections you actually received. Give at most ten citations; several from the same section are fine when they are separate passages
- If the retrieved rules do not cover the question, return as many citations as do bear on it, and add a final entry {"source": 0, "quote": "", "about": "no rule found for: ..."} naming what is missing

Reason step-by-step to yourself, then output the JSON."""

CITE_PROMPT_TEMPLATE = """## Initial Rules Search Results

{context}

## Question

{question}

Find and quote the rules text that a reader needs to answer this question, searching for more rules if needed. Reason step-by-step to yourself, then give the JSON object of citations."""

CITE_FOLLOWUP_TEMPLATE = """## Follow-up Question

{question}

Find and quote the rules text for this follow-up in the context of the conversation so far. The rules sections already delivered keep their SOURCE numbers; quote them by the same numbers. If answering needs rules that have not been retrieved yet, use search_rules or follow_link first. Reason step-by-step to yourself, then give the JSON object of citations."""

_CITATIONS_START_RE = re.compile(r"\{\s*\"citations\"")
_HEADING_LINE_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*$", re.MULTILINE)
_ANCHOR_RE = re.compile(r"\s*\{#[^}]+\}")
_ELLIPSIS_RE = re.compile(r"\s*(?:\.\.\.|…)\s*")
# *italic* markers (bold is already stripped by clean_text); spell names in
# rules text are italic and the model copies them with or without the stars.
_ITALIC_RE = re.compile(r"(?<![*\w])\*(?!\*)([^*\n]+?)\*(?!\*)")


def display_text(text: str) -> str:
    """Cleaned section text without the italic markers, for display."""
    return _ITALIC_RE.sub(r"\1", text)


@dataclass
class CiteResult:
    """The verified citations for a question, grouped by source.

    ``citations`` is a list of source records (``n``, ``title``, ``name``,
    ``url``, ``page``, ``heading``) each with ``quotes``: a list of
    ``{text, about, heading, url}`` in the order the model gave them.
    ``missing`` holds the model's notes on what it could not find.
    ``dropped`` counts quotes rejected as not verbatim, ``unparsed`` is set
    when the final message held no citations JSON at all (``raw`` keeps
    that text), and ``sources`` is everything the judge received.
    """

    citations: list[dict] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    dropped: int = 0
    unparsed: bool = False
    raw: str = ""
    sources: list[dict] = field(default_factory=list)
    conversation: Conversation | None = None


def parse_citations(text: str) -> list[dict] | None:
    """The ``{"citations": [...]}`` object in the model's final message.

    The last such object in the text wins (the model may reason first).
    Returns None when there is none, else the list of ``{source, quote,
    about}`` entries with the fields coerced to int/str.
    """
    decoder = json.JSONDecoder()
    found = None
    for m in _CITATIONS_START_RE.finditer(text):
        try:
            obj, _end = decoder.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("citations"), list):
            found = obj["citations"]
    if found is None:
        return None
    entries = []
    for item in found:
        if not isinstance(item, dict):
            continue
        try:
            source = int(item.get("source", 0))
        except (TypeError, ValueError):
            continue
        quote = item.get("quote")
        about = item.get("about")
        entries.append({
            "source": source,
            "quote": quote.strip() if isinstance(quote, str) else "",
            "about": about.strip() if isinstance(about, str) and about.strip() else None,
        })
    return entries[:CITE_MAX_QUOTES]


def section_blocks(content: str) -> list[tuple[str | None, str]]:
    """``(heading, cleaned text)`` for each heading-delimited block of a section.

    The heading a section opens with is its own, not a sub-heading, so its
    block (and any text before the first heading) carries None; later
    blocks carry the sub-heading they sit under. Used to find which
    sub-heading a quote comes from.
    """
    matches = list(_HEADING_LINE_RE.finditer(content))
    blocks: list[tuple[str | None, str]] = []
    if not matches:
        blocks.append((None, clean_text(content)))
    else:
        if content[:matches[0].start()].strip():
            blocks.append((None, clean_text(content[:matches[0].start()])))
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
            own = i == 0 and not content[:m.start()].strip()
            heading = None if own else _ANCHOR_RE.sub("", m.group(2)).strip("* ")
            blocks.append((heading, clean_text(content[m.end():end])))
    return [(h, t) for h, t in blocks if t]


def verify_quote(quote: str, content: str, title: str | None = None) -> dict | None:
    """Locate ``quote`` in the section's cleaned text.

    A quote with ellipses is checked piece by piece, and shown with the
    pieces joined by an ellipsis. Returns ``{"text", "heading"}`` with the
    text as it appears in the section (so the model's whitespace and
    quote normalization is undone) and the sub-heading it sits under, or
    None if any piece is not verbatim.
    """
    pieces = [p for p in _ELLIPSIS_RE.split(display_text(clean_text(quote))) if p.strip()]
    if not pieces:
        return None
    blocks = [(h, display_text(t)) for h, t in section_blocks(content)]
    whole = display_text(clean_text(content))
    texts: list[str] = []
    heading: str | None = None
    for piece in pieces:
        found = None
        for block_heading, text in blocks:
            span = locate_quote(piece, text, max_chars=CITE_MAX_QUOTE_CHARS)
            if span is not None:
                found = text[span[0]:span[1]]
                if heading is None:
                    heading = block_heading
                break
        if found is None:
            # A quote that runs across a sub-heading boundary
            span = locate_quote(piece, whole, max_chars=CITE_MAX_QUOTE_CHARS)
            if span is None:
                return None
            found = whole[span[0]:span[1]]
        texts.append(found)
    if heading is not None and title and heading.strip().lower() == title.strip().lower():
        heading = None
    return {"text": " … ".join(texts), "heading": heading}


def build_citations(entries: list[dict], answer: RulesAnswer,
                    content_for: "callable[[dict], str | None]") -> tuple[list[dict], list[str], int]:
    """Group verified quotes by source record, in order of first citation.

    Returns ``(citations, missing, dropped)``.
    """
    registry = answer.registry
    grouped: dict[int, dict] = {}
    missing: list[str] = []
    dropped = 0
    for entry in entries:
        if entry["source"] == 0 or not entry["quote"]:
            if entry.get("about"):
                missing.append(entry["about"])
            continue
        source = registry.get(entry["source"]) if registry else None
        if source is None:
            dropped += 1
            continue
        content = content_for(source)
        verified = verify_quote(entry["quote"], content, title=source.get("title")) if content else None
        if verified is None:
            dropped += 1
            print(f"{Colors.RED}[Cite] dropped non-verbatim quote for S{source['n']}:{Colors.RESET} "
                  f"{Colors.DIM}{entry['quote'][:100]!r}{Colors.RESET}", file=sys.stderr)
            continue
        record = grouped.get(source["n"])
        if record is None:
            record = {**source, "quotes": []}
            grouped[source["n"]] = record
        anchor = section_anchor(content, verified["heading"]) if verified["heading"] else None
        page = source.get("page") or ""
        record["quotes"].append({
            "text": verified["text"],
            "about": entry.get("about"),
            "heading": verified["heading"],
            "url": f"{page}#{anchor}" if page and anchor else source.get("url") or page,
        })
    citations = list(grouped.values())
    for record in citations:
        # The record deep-links where its first quote sits
        record["url"] = record["quotes"][0]["url"]
        record["heading"] = record["quotes"][0]["heading"]
    return citations, missing, dropped


def cite_rules(
    question: str,
    n_results: int = 7,
    model: str = "sonnet",
    verbose: bool = False,
    rerank: bool = True,
    use_tools: bool = True,
    reranker_model: str | None = None,
    timing: bool = False,
    store: RulesVectorStore | None = None,
    conversation: Conversation | None = None,
    client: anthropic.Anthropic | None = None,
) -> CiteResult:
    """Run the judge's research loop and return verified quotations, no ruling.

    Takes the arguments of ``answer_rules_question``. The model may search
    and follow links as in a ruling; its final message is parsed for the
    citations JSON and every quote is verified against the section text.
    """
    store = store or RulesVectorStore()
    answer = answer_rules_question(
        question, n_results=n_results, model=model, verbose=verbose, rerank=rerank,
        use_tools=use_tools, reranker_model=reranker_model, timing=timing, store=store,
        conversation=conversation, system_prompt=CITE_SYSTEM_PROMPT,
        prompt_template=CITE_PROMPT_TEMPLATE, followup_template=CITE_FOLLOWUP_TEMPLATE,
        client=client,
    )
    registry = answer.registry

    def content_for(source: dict) -> str | None:
        text = registry.content(source["n"]) if registry else None
        if text is None and source.get("id"):
            text = store.section_content(source["id"])
        return text

    entries = parse_citations(answer.text)
    if entries is None:
        print(f"{Colors.RED}[Cite] no citations JSON in the final message{Colors.RESET}", file=sys.stderr)
        return CiteResult(unparsed=True, raw=answer.text, sources=answer.sources,
                          conversation=answer.conversation)
    citations, missing, dropped = build_citations(entries, answer, content_for)
    kept = sum(len(c["quotes"]) for c in citations)
    print(f"{Colors.DIM}[Cite] {kept} quote(s) from {len(citations)} section(s), {dropped} dropped{Colors.RESET}",
          file=sys.stderr)
    return CiteResult(citations=citations, missing=missing, dropped=dropped, raw=answer.text,
                      sources=answer.sources, conversation=answer.conversation)


def format_cite(result: CiteResult, color: bool = True) -> str:
    """Plain-text rendering of cite results for the CLI."""
    bold, dim, reset = (Colors.BOLD, Colors.DIM, Colors.RESET) if color else ("", "", "")
    out: list[str] = []
    if result.unparsed:
        out.append("The model gave no citations. Its final message was:")
        out.append(result.raw.strip())
        return "\n".join(out) + "\n"
    for record in result.citations:
        out.append(f"{bold}[S{record['n']}] {record['title']}{reset} {dim}({record['name']}){reset}")
        for quote in record["quotes"]:
            label = quote["about"] or ""
            where = f" › {quote['heading']}" if quote.get("heading") else ""
            if label or where:
                out.append(f"   {dim}{label}{where.lstrip() if not label else where}{reset}")
            for line in quote["text"].splitlines():
                out.append(f"   > {line}")
            out.append(f"   {dim}{quote['url']}{reset}")
            out.append("")
    for note in result.missing:
        out.append(f"{dim}Not found: {note}{reset}")
        out.append("")
    if result.dropped:
        out.append(f"{dim}({result.dropped} quote(s) dropped as not verbatim){reset}")
    return "\n".join(out).rstrip() + "\n"


def cite_interactive(
    n_results: int = 7,
    model: str = "sonnet",
    rerank: bool = True,
    use_tools: bool = True,
    verbose: bool = False,
    reranker_model: str | None = None,
    timing: bool = False,
) -> None:
    """REPL that prints verified citations for each question; follow-ups continue the conversation."""
    print("Pathfinder 1e Rules Citations")
    print("Each question returns verbatim quotations from the rules the judge found, no ruling.")
    print("Further questions are follow-ups in the same conversation; type 'new' to start a fresh one.")
    print("Type 'quit' or 'exit' to stop.\n")
    store = RulesVectorStore()
    store.warmup()
    conversation: Conversation | None = None
    while True:
        try:
            question = input("Follow-up: " if conversation else "Cite: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break
        if not question:
            continue
        if question.lower() in ("quit", "exit", "q"):
            print("Goodbye!")
            break
        if question.lower() in ("new", "reset", "/new"):
            conversation = None
            print("Starting a new conversation.\n")
            continue
        try:
            result = cite_rules(
                question, n_results=n_results, model=model, rerank=rerank, use_tools=use_tools,
                verbose=verbose, reranker_model=reranker_model, timing=timing, store=store,
                conversation=conversation,
            )
            conversation = result.conversation
            print()
            print(format_cite(result))
        except Exception as e:
            print(f"{Colors.RED}Error: {e}{Colors.RESET}\n", file=sys.stderr)
