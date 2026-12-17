"""RAG-powered Pathfinder 1e rules assistant."""

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field

import anthropic
from dotenv import load_dotenv

from pfruleslawyer.core import TimingContext, optional_timing
from pfruleslawyer.search import RulesVectorStore

load_dotenv()

MODEL_IDS = {
    "sonnet": "claude-sonnet-5-5",
    "opus": "claude-opus-5-5",
    "haiku": "claude-haiku-5-5",
}

# USD per million tokens (first-party API rates). Cache writes bill at 1.25x input.
MODEL_PRICING = {
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.20, "cache_write": 2.50},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125},
}


def count_tokens(usages: list) -> dict:
    """Sum the token counts of several API responses' `usage` objects."""
    tokens = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    for u in usages:
        tokens["input"] += u.input_tokens
        tokens["output"] += u.output_tokens
        tokens["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        tokens["cache_write"] += getattr(u, "cache_creation_input_tokens", 0) or 0
    return tokens


def total_cost(usages: list, model_id: str) -> float | None:
    """USD cost of several model calls, or None when the model has no pricing."""
    prices = MODEL_PRICING.get(model_id)
    if prices is None:
        return None
    tokens = count_tokens(usages)
    return sum(tokens[k] * prices[k] for k in tokens) / 1_000_000


def summarize_cost(usages: list, model_id: str) -> str:
    """Total token usage and USD cost across all model calls in one query."""
    tokens = count_tokens(usages)
    parts = f"{len(usages)} call(s), {tokens['input']:,} in / {tokens['output']:,} out"
    if tokens["cache_read"] or tokens["cache_write"]:
        parts += f", {tokens['cache_read']:,} cache read / {tokens['cache_write']:,} cache write"
    cost = total_cost(usages, model_id)
    if cost is None:
        return f"{parts} (no pricing for {model_id})"
    return f"${cost:.4f} ({parts})"

# Searches and links the judge may make per question.
MAX_TOOL_CALLS = 5

SEARCH_TOOL = {
    "name": "search_rules",
    "description": "Search the Pathfinder 1e rules database for additional rules sections. Use this when you need more information about specific rules, conditions, abilities, or mechanics not covered in the provided context. It's best to use this to look up one specific term or mechanic at a time. The output will indicate if some of the results are rules sections that were already retrieved in the initial search or a previous use of this tool. If all or most of the results of your search were already retrieved, you've exhausted the available rules and should assume there's nothing more relevant, or try a different search topic.",
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The search query - be specific about what rule or mechanic you're looking for"
            }
        },
        "required": ["query"]
    }
}

FOLLOW_LINK_TOOL = {
    "name": "follow_link",
    "description": "Follow a link to retrieve the rules content at that URL. Use this when you see a link in the rules text that you want to read. Supports URLs with fragments (e.g., #TOC-Grapple) to jump to specific sections.",
    "input_schema": {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "The URL to follow (can include #fragment to jump to a specific section)"
            }
        },
        "required": ["url"]
    }
}

SYSTEM_PROMPT = """You are a Pathfinder 1st Edition rules expert. You will be provided with relevant rules context to answer questions.

You have two tools available:
- search_rules: Search for rules by topic when you need information not in the provided context
- follow_link: Follow a URL link in the rules text to read the linked content

Guidelines:
- Base your answer on the rules provided and any additional rules you retrieve
- If a rule references another rule without definition, use search_rules or follow_link to look it up
  - Example: If the shape change ability says it works "as with polymorph", search for "polymorph"
  - Example: If you see a link like [grappled](https://...), use follow_link to read it
- Stay with the creature, class, option or situation the question names. The search often returns a same-named ability, feature or rule that belongs to something else (an eidolon evolution when the question is about a dragon's frightful presence, another class's or an archetype's version of a class feature, a variant from another subsystem). Such a section does not govern the case asked about. Do not cite it and do not mention it, not even to note that its wording agrees with or differs from the rule asked about. The one exception: when no retrieved text states the rule for the asker's own case, you may rely on the closest version's text, saying so and why it applies; even then cite that one text alone and do not bring in further versions as corroboration
- Answer the question asked. Do not add side notes about variants, other classes or situations the user did not raise unless the ruling depends on them
- If the context doesn't contain enough information to fully answer, say so
- Every rules section you receive is headed `# SOURCE n: Title`. In your final answer, cite the sections your ruling relies on by putting their marker right after the claim they support: `[S2]`, or `[S2, S5]` when several apply. Use the number from the heading. Cite only sections that actually support the statement; a section you read but did not rely on is not a citation. Do not append a list of sources at the end; the markers are enough.
- Be concise but thorough
- If rules interact in complex ways, explain the interaction clearly
- The user may ask follow-up questions after your ruling. Answer them in the context of the conversation so far: the sections already delivered keep their SOURCE numbers and can be cited again, and you may search for more rules when the follow-up needs them. If a follow-up shows an earlier ruling was wrong, say so plainly and correct it
- Only give the "common table ruling" or the "stronger reading" or your own opinion on a ruling if EXPLICITLY asked by the user. Stick to the RAW reading otherwise.

Rules Interpretation:
- The Pathfinder system says "Specific trumps general". A rule that applies to a broad category is trumped by another rule calling out a specific case that behaves differently than the general rule. Use the most specific ruling available to you.
- Pay close attention to specific wording and constraints. Many terms like "threatened", "in melee", "standard attack" all have precise technical meanings in the system - adhere to them. Look them up if you aren't sure.
- Reason logically from the text. DO NOT assume, or draw conclusions that aren't backed by the rules. Give the RAW ruling and explain if there is grey area for a DM to interpret.
- Avoid editorializing, but you can explain in the grey area section why a DM might rule one way or another with citations to possible relevant rules.
"""

USER_PROMPT_TEMPLATE = """## Initial Rules Search Results

{context}

## Question

{question}

Please answer the question based on these rules or search for more rules if needed. Reason step-by-step to yourself before you give your final answer."""

FOLLOWUP_PROMPT_TEMPLATE = """## Follow-up Question

{question}

Answer in the context of the conversation so far. The rules sections already delivered keep their SOURCE numbers; cite them the same way. If answering needs rules that have not been retrieved yet, use search_rules or follow_link first. Reason step-by-step to yourself before you give your final answer."""


# ANSI color codes for output
class Colors:
    CYAN = "\033[36m"      # Search queries, context headers
    YELLOW = "\033[33m"    # Section titles
    DIM = "\033[2m"        # Scores, debug info
    MAGENTA = "\033[35m"   # Model reasoning
    RED = "\033[31m"       # Warnings
    GREEN = "\033[32m"     # Success messages
    BOLD = "\033[1m"       # Result titles
    RESET = "\033[0m"      # Reset to default


# Sections longer than this whose bulk is link URLs (item tables, lists of
# subpages) are delivered without the URLs. The linked pages are indexed by
# title, so the judge retrieves an item by name instead of by link.
LINK_TABLE_MIN_CHARS = 20000
LINK_TABLE_MIN_REDUCTION = 0.5

_MD_LINK_RE = re.compile(r'\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)')
_BARE_URL_RE = re.compile(r'<?https?://\S+>?')


def strip_link_urls(content: str) -> str:
    """Replace markdown links with their text and drop bare URLs."""
    text = _MD_LINK_RE.sub(r'\1', content)
    text = _BARE_URL_RE.sub('', text)
    return re.sub(r'[ \t]{2,}', ' ', text)


def compact_link_table(content: str) -> tuple[str, bool]:
    """Compact a section whose bulk is link URLs.

    Applies only to long sections where removing URLs shrinks them by at
    least half, which singles out reference tables and subpage lists
    (hundreds of item links) and leaves long prose alone. The lead-in text
    and every row survive; only the URLs go.

    Returns:
        (content, compacted)
    """
    if len(content) < LINK_TABLE_MIN_CHARS:
        return content, False
    stripped = strip_link_urls(content)
    if len(stripped) > len(content) * (1 - LINK_TABLE_MIN_REDUCTION):
        return content, False
    link_count = len(_MD_LINK_RE.findall(content))
    note = (
        f"\n\n*{link_count} links were removed from this reference list to save space. "
        f"Items, weapons, spells, feats and monsters named here are indexed by name: use search_rules "
        f"with the exact name to read one.*"
    )
    return stripped.rstrip() + note, True


class SourceRegistry:
    """Numbers every section delivered to the judge so the answer can cite it.

    A section gets one number the first time it is delivered, whether that
    is in the initial search, a search_rules result or a follow_link result,
    so `# SOURCE 4` names the same section wherever it appears and `[S4]` in
    the answer resolves unambiguously.
    """

    def __init__(self):
        self._numbers: dict[str, int] = {}
        self._sources: list[dict] = []
        # Section text by number, for checking quotes against it (cite mode).
        # Not part of the serialized source records; a restored registry has
        # none until the section is delivered again.
        self._contents: dict[int, str] = {}

    @classmethod
    def from_sources(cls, sources: list[dict]) -> "SourceRegistry":
        """Rebuild a registry from the source records an earlier answer returned.

        Lets a follow-up question keep the numbering of everything the judge
        has already received. Records must be numbered 1..N in order, as
        `sources` returns them.
        """
        registry = cls()
        for expected, src in enumerate(sources, 1):
            if src.get("n") != expected:
                raise ValueError(f"source records must be numbered 1..N in order; got {src.get('n')} at position {expected}")
            record = dict(src)
            key = record.get("id") or f"{record.get('page')}::{record.get('title')}"
            registry._numbers[key] = expected
            registry._sources.append(record)
        return registry

    def register(self, result: dict) -> int:
        """Return the number for a section, assigning the next one if new."""
        key = result.get("id") or f"{result.get('source_file')}::{result.get('title')}"
        n = self._numbers.get(key)
        if n is None:
            n = len(self._sources) + 1
            self._numbers[key] = n
            self._sources.append(source_from_result(result, n))
        if result.get("content") and n not in self._contents:
            self._contents[n] = result["content"]
        return n

    def get(self, n: int) -> dict | None:
        if 1 <= n <= len(self._sources):
            return self._sources[n - 1]
        return None

    def content(self, n: int) -> str | None:
        """The text of section `n` as delivered, if it was delivered this question."""
        return self._contents.get(n)

    @property
    def sources(self) -> list[dict]:
        """Every delivered section, in number order."""
        return list(self._sources)

    @property
    def ids(self) -> set[str]:
        """Section ids of everything delivered, for deduplicating later searches."""
        return {s["id"] for s in self._sources if s.get("id")}


_HEADING_ANCHOR_RE = re.compile(r"^#{1,6}\s+(.*?)\s*\{#([^}]+)\}\s*#*\s*$", re.M)


def section_anchor(content: str, heading: str | None = None) -> str | None:
    """The page anchor id for a section, or for one of its sub-headings.

    The scraper keeps each heading's `<span id>` as `{#anchor}` on the
    markdown heading, and those ids exist on the live d20pfsrd page, so
    `page#anchor` scrolls to the heading. With `heading`, the anchor of the
    matching sub-heading is preferred; otherwise (or if it has no anchor)
    the section's own heading, which comes first, is used.
    """
    first = None
    for m in _HEADING_ANCHOR_RE.finditer(content or ""):
        text, anchor = m.group(1).strip(), m.group(2)
        if first is None:
            first = anchor
        if heading and text == heading.strip():
            return anchor
    return first


def source_from_result(result: dict, n: int | None = None) -> dict:
    """Build the source record the UI shows for a search or follow_link result.

    `url` deep-links to the cited heading on d20pfsrd when the section has
    an anchor; `page` is the bare page URL.
    """
    page = result.get("source_file")
    if not page and "::" in (result.get("id") or ""):
        # follow_link results carry no source_file; the id is url::section_id
        page = result["id"].rsplit("::", 1)[0]
    page = page or ""
    heading = result.get("best_passage_heading")
    if heading == result["title"]:
        heading = None
    anchor = section_anchor(result.get("content") or "", heading)
    url = f"{page}#{anchor}" if page and anchor else page
    return {
        "n": n,
        "id": result.get("id"),
        "title": result["title"],
        "name": result.get("source_name") or page,
        "url": url,
        "page": page,
        "heading": heading,
    }


# `[S3]`, `[S2, S5]`, `[S2,S5]`, `[S1, 4]` all count; the number list is
# re-parsed from the matched group.
_CITATION_RE = re.compile(r"\[S(\d+)((?:\s*,\s*S?\d+)*)\]")


def cited_numbers(text: str) -> list[int]:
    """Source numbers cited in text, in order of first appearance, deduplicated."""
    seen: list[int] = []
    for m in _CITATION_RE.finditer(text):
        for num in [m.group(1)] + re.findall(r"\d+", m.group(2)):
            n = int(num)
            if n not in seen:
                seen.append(n)
    return seen


def extract_citations(text: str, registry: SourceRegistry) -> list[dict]:
    """Resolve the `[Sn]` markers in an answer to source records.

    Markers naming a number the judge never received are dropped.
    """
    cited = []
    for n in cited_numbers(text):
        source = registry.get(n)
        if source is not None:
            cited.append(source)
    return cited


@dataclass
class Conversation:
    """Everything needed to ask a follow-up question after a ruling.

    `messages` is the API message history so far (JSON-serializable dicts,
    ending with the judge's last answer) and `sources` the registry records
    behind it, in number order. The server keeps no state: callers hold the
    conversation and pass it back with the next question.
    """
    messages: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)


@dataclass
class RulesAnswer:
    """A ruling plus the sources behind it."""
    text: str
    citations: list[dict] = field(default_factory=list)  # cited, in order of first citation
    sources: list[dict] = field(default_factory=list)    # everything the judge received
    conversation: Conversation | None = None             # pass back to ask a follow-up
    registry: SourceRegistry | None = field(default=None, repr=False)  # numbering and section text
    cost_usd: float | None = None                        # all model calls behind this answer
    tool_calls: int = 0                                  # searches and links the judge made
    tokens: dict = field(default_factory=dict)           # input/output/cache_read/cache_write totals


def content_to_dicts(content) -> list[dict]:
    """Dump a response's content blocks to plain dicts.

    Current models emit signed thinking blocks alongside text and tool_use;
    they must go back to the API unchanged on the next turn, so history is
    kept as the SDK's own blocks (as JSON-serializable dicts) rather than
    rebuilt by hand.
    """
    return [block.model_dump(mode="json", exclude_none=True) for block in content]


def start_followup(conversation: Conversation, question: str,
                   template: str = FOLLOWUP_PROMPT_TEMPLATE) -> tuple[SourceRegistry, list[dict]]:
    """Restore a conversation and append the follow-up question.

    No initial search is run for a follow-up: the judge already holds the
    sections behind its ruling and uses search_rules for anything new.
    """
    registry = SourceRegistry.from_sources(conversation.sources)
    messages = list(conversation.messages)
    messages.append({"role": "user", "content": template.format(question=question)})
    return registry, messages


def tool_limit_results(tool_uses) -> list[dict]:
    """tool_result blocks that close out tool calls the loop refused to run.

    Every tool_use in history needs a matching tool_result or the next
    request is rejected, so a turn cut off at the tool-call limit is closed
    with these before the conversation is handed back.
    """
    return [
        {"type": "tool_result", "tool_use_id": tu["id"] if isinstance(tu, dict) else tu.id,
         "content": "Tool call limit reached for this question. Answer with the rules already retrieved."}
        for tu in tool_uses
    ]


def format_section_for_judge(title: str, source: str, content: str, heading_prefix: str = "###",
                             best_passage_heading: str | None = None) -> str:
    """Render one section as the judge sees it, compacting link tables."""
    header = f"{heading_prefix} {title} (from {source})"
    if best_passage_heading and best_passage_heading != title:
        header += f"\n*Most relevant subsection: {best_passage_heading}*"
    body, _ = compact_link_table(content)
    return f"{header}\n\n{body}"


def format_context(results: list[dict], max_sections: int = 5,
                   registry: SourceRegistry | None = None) -> str:
    """Format search results as context for the prompt.

    Args:
        results: List of search results from vector store
        max_sections: Maximum number of sections to include
        registry: Numbers the sections for citation. Without one, sections
            are numbered from 1 in this call only.

    Returns:
        Formatted context string
    """
    sections = []
    for i, result in enumerate(results[:max_sections], 1):
        if registry is not None:
            i = registry.register(result)
        # Extract just the content part (after the metadata header)
        content = result.get("content", "")
        # The content includes Title/Description/Keywords header, extract just the rules
        if "\n\n" in content:
            # Skip the metadata header we added during indexing
            parts = content.split("\n\n", 1)
            if len(parts) > 1:
                content = parts[1]

        source = result.get('source_name', result['source_file'])
        sections.append(format_section_for_judge(
            result['title'], source, content, heading_prefix=f"# SOURCE {i}:",
            best_passage_heading=result.get('best_passage_heading'),
        ))

    return "\n\n---\n\n".join(sections)


def format_score_breakdown(result: dict, indent: str = "      ") -> list[str]:
    """Format score breakdown lines for a search result.

    Returns list of formatted strings ready to print.
    """
    lines = []

    # Combined/rerank score if available, otherwise retrieval score
    if 'combined_score' in result:
        lines.append(f"{indent}{Colors.DIM}combined: {result['combined_score']:.3f} (rerank: {result['rerank_contribution']:.3f}, retrieval: {result['retrieval_contribution']:.3f}){Colors.RESET}")
    else:
        lines.append(f"{indent}{Colors.DIM}score: {result['score']:.3f}{Colors.RESET}")

    # Retrieval breakdown components
    components = [f"semantic: {result.get('semantic_score', 0):.3f}"]
    if result.get('keyword_boost', 0) > 0:
        components.append(f"keyword: +{result['keyword_boost']:.2f}")
    if result.get('subheading_boost', 0) > 0:
        components.append(f"subheading: +{result['subheading_boost']:.2f}")
    if result.get('title_boost', 0) > 0:
        components.append(f"title: +{result['title_boost']:.2f}")
    lines.append(f"{indent}{Colors.DIM}retrieval breakdown: {', '.join(components)}{Colors.RESET}")

    return lines


def print_search_results(results: list[dict], verbose: bool = False,
                         seen_ids: set[str] | None = None) -> None:
    """Print search results to stderr for debugging.

    Duplicates (results in seen_ids) are shown with [DUP] marker but their
    content is skipped to match what the LLM actually receives.
    """
    # Count duplicates if tracking
    if seen_ids:
        new_count = sum(1 for r in results if r["id"] not in seen_ids)
        dup_count = len(results) - new_count
        if dup_count > 0:
            print(f"  {Colors.DIM}Found {len(results)} sections ({dup_count} duplicate, {new_count} new):{Colors.RESET}", file=sys.stderr)
        else:
            print(f"  {Colors.DIM}Found {len(results)} sections:{Colors.RESET}", file=sys.stderr)
    else:
        print(f"  {Colors.DIM}Found {len(results)} sections:{Colors.RESET}", file=sys.stderr)

    for r in results:
        source = r.get('source_name', r['source_file'])
        is_dup = seen_ids and r["id"] in seen_ids
        dup_marker = f" {Colors.RED}[DUP]{Colors.RESET}" if is_dup else ""
        print(f"    {Colors.YELLOW}- {r['title']}{Colors.RESET} {Colors.DIM}({source}){Colors.RESET}{dup_marker}", file=sys.stderr)

        # Always show score breakdown
        for line in format_score_breakdown(r, indent="        "):
            print(line, file=sys.stderr)
        heading = r.get('best_passage_heading')
        if heading and heading != r['title']:
            print(f"        {Colors.DIM}best passage under: {heading}{Colors.RESET}", file=sys.stderr)


def execute_search(query: str, store: RulesVectorStore, n_results: int = 5,
                   rerank: bool = True, verbose: bool = False,
                   seen_ids: set[str] | None = None,
                   reranker_model: str | None = None,
                   original_query: str | None = None,
                   registry: SourceRegistry | None = None) -> tuple[str, list[str], list[dict]]:
    """Execute a search and return formatted results for tool response.

    Args:
        query: Search query string
        store: Vector store to search
        n_results: Number of results to retrieve
        rerank: Whether to use cross-encoder reranking
        verbose: Whether to print debug info
        seen_ids: Set of chunk IDs already retrieved this session
        reranker_model: Reranker model to use (default: jev)
        original_query: The original user question (for LLM reranker context)
        registry: Numbers new sections consistently with earlier deliveries

    Returns:
        Tuple of (formatted_context, list_of_new_ids, list_of_new_results)
    """
    results = store.query(
        query, n_results=n_results, rerank=rerank, reranker_model=reranker_model,
        original_query=original_query
    )

    # Separate new vs already-seen results
    if seen_ids:
        new_results = [r for r in results if r["id"] not in seen_ids]
        duplicate_count = len(results) - len(new_results)
    else:
        new_results = results
        duplicate_count = 0

    # Print search results with dedup status
    print_search_results(results, verbose, seen_ids=seen_ids)

    # Build response with dedup info
    if duplicate_count > 0:
        header = f"*{duplicate_count} of {len(results)} results already retrieved; showing {len(new_results)} new result(s)*\n\n"
    else:
        header = ""

    new_ids = [r["id"] for r in new_results]
    formatted = format_context(new_results, max_sections=n_results, registry=registry)

    return header + formatted, new_ids, new_results


def format_followed_section(result: dict, registry: SourceRegistry | None = None) -> str:
    """Render a follow_link result for the judge, numbered like search results."""
    prefix = "###"
    if registry is not None:
        prefix = f"# SOURCE {registry.register(result)}:"
    text = format_section_for_judge(result['title'], result['source_name'], result['content'],
                                    heading_prefix=prefix)
    # Kept outside the section body: none of this is rules text to quote
    if result.get("note"):
        text = f"*Note: {result['note']}*\n\n{text}"
    if result.get("other_sections"):
        text += ("\n\n---\n\n*The link names a page of several sections; the one above is only the first. "
                 "To read another, follow its link or search for its title:*\n"
                 + "\n".join(f"- {s}" for s in result["other_sections"]))
    return text


def format_link_error(result: dict) -> str:
    """Render a failed follow_link for the judge, with the sections it could read instead."""
    text = f"Error: {result['error']}"
    if result.get("note"):
        text += f"\nNote: {result['note']}"
    if result.get("available_sections"):
        text += "\nAvailable sections:\n" + "\n".join(f"- {s}" for s in result["available_sections"])
    return text


def ask_rules_question(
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
) -> str:
    """Ask a question about Pathfinder rules and return the answer text.

    See answer_rules_question() for the arguments; this drops the citations.
    """
    return answer_rules_question(
        question, n_results=n_results, model=model, verbose=verbose, rerank=rerank,
        use_tools=use_tools, reranker_model=reranker_model, timing=timing, store=store,
        conversation=conversation,
    ).text


def answer_rules_question(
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
    system_prompt: str = SYSTEM_PROMPT,
    prompt_template: str = USER_PROMPT_TEMPLATE,
    followup_template: str = FOLLOWUP_PROMPT_TEMPLATE,
    client: anthropic.Anthropic | None = None,
    extra_tools: list[dict] | None = None,
    tool_handlers: dict[str, Callable[[dict, "SourceRegistry"], str]] | None = None,
    max_tool_calls: int = MAX_TOOL_CALLS,
    initial_search: bool = True,
    max_tokens: int = 8192,
    cache_prompt: bool = False,
    limit_note: str | None = None,
) -> RulesAnswer:
    """Ask a question about Pathfinder rules using RAG.

    Args:
        question: The rules question to answer
        n_results: Number of relevant sections to retrieve
        model: Model to use ('sonnet' or 'opus')
        verbose: Whether to print debug info
        rerank: Whether to use cross-encoder reranking
        use_tools: Whether to allow model to issue additional searches
        reranker_model: Reranker model to use (default: jev)
        timing: Whether to show timing breakdown for operations
        store: Vector store to search. Pass one when asking several
            questions in a process; building one reloads the indices.
        conversation: The conversation a previous answer returned, to ask
            `question` as a follow-up to it. The judge keeps the sections
            and numbering it already has and runs no initial search; it
            searches for more rules itself when the follow-up needs them.
        system_prompt, prompt_template, followup_template: Override the
            judge's instructions. Cite mode (`rag.cite`) runs the same loop
            with prompts that ask for quotations instead of a ruling.
        client: Anthropic client to use (tests pass a fake).
        extra_tools, tool_handlers: More tools beside search_rules and
            follow_link, and for each its handler, called with the tool
            input and the source registry and returning the tool_result
            text. Builder mode (`rag.builder`) adds its options tools here.
        max_tool_calls: Tool calls allowed per question.
        initial_search: Run the rules search for the question first. Without
            it the first prompt is `prompt_template` with an empty context.
        max_tokens: Output cap per model call.
        cache_prompt: Mark the system prompt and the end of the history for
            prompt caching, so each turn of a long tool loop re-reads the
            earlier turns from cache.
        limit_note: When set, every tool result batch ends with a line saying
            how many tool calls are left, and the turn after the limit keeps
            the tools (with ``tool_choice: none``, so the cached prefix holds)
            and adds this note as an instruction to answer now. Without it the
            final turn drops the tools, as rulings do.

    Returns:
        The answer text (with inline `[Sn]` markers), the sources it cites,
        every source the judge received, and the conversation to pass back
        for a follow-up.
    """
    # Initialize timing context if requested
    ctx = TimingContext() if timing else None

    # Initialize vector store and client
    if store is None:
        with optional_timing(ctx, "Vector store init"):
            store = RulesVectorStore()
    client = client or anthropic.Anthropic()

    if conversation is not None:
        print(f"{Colors.CYAN}[Follow-up]{Colors.RESET} \"{question}\" "
              f"{Colors.DIM}({len(conversation.sources)} sections already delivered){Colors.RESET}", file=sys.stderr)
        registry, messages = start_followup(conversation, question, template=followup_template)
    elif not initial_search:
        registry = SourceRegistry()
        messages = [{"role": "user", "content": prompt_template.format(context="", question=question)}]
    else:
        # Initial search for relevant sections
        print(f"{Colors.CYAN}[Initial search]{Colors.RESET} \"{question}\"", file=sys.stderr)
        with optional_timing(ctx, "Initial search"):
            results = store.query(question, n_results=n_results, rerank=rerank, reranker_model=reranker_model)

        registry = SourceRegistry()

        # Print retrieved sections info
        print(f"{Colors.CYAN}Found {len(results)} relevant sections:{Colors.RESET}", file=sys.stderr)
        for r in results:
            source = r.get('source_name', r['source_file'])
            print(f"  {Colors.YELLOW}- {r['title']}{Colors.RESET} {Colors.DIM}({source}){Colors.RESET}", file=sys.stderr)

            # Show score breakdown
            for line in format_score_breakdown(r):
                print(line, file=sys.stderr)
        print(file=sys.stderr)

        # Format context and prompt
        context = format_context(results, max_sections=n_results, registry=registry)
        user_prompt = prompt_template.format(context=context, question=question)

        # Show context once (as sent to model) in verbose mode
        if verbose:
            print(f"{Colors.DIM}{'='*60}{Colors.RESET}", file=sys.stderr)
            print(f"{Colors.CYAN}[Context sent to model]{Colors.RESET}", file=sys.stderr)
            print(f"{Colors.DIM}{'='*60}{Colors.RESET}", file=sys.stderr)
            print(f"{Colors.DIM}{context}{Colors.RESET}", file=sys.stderr)
            print(f"{Colors.DIM}{'='*60}{Colors.RESET}\n", file=sys.stderr)

        # Build messages for the conversation
        messages = [{"role": "user", "content": user_prompt}]

    # Track seen chunk IDs for deduplication across tool calls
    seen_ids = registry.ids
    model_id = MODEL_IDS[model]

    # Agentic loop - allow model to issue additional searches
    tool_handlers = tool_handlers or {}
    tools = [SEARCH_TOOL, FOLLOW_LINK_TOOL] + list(extra_tools or [])
    tool_calls = 0
    model_turn = 0
    usages = []

    def finish(text: str) -> RulesAnswer:
        print(f"{Colors.DIM}[Cost] {summarize_cost(usages, model_id)}{Colors.RESET}", file=sys.stderr)
        if ctx:
            print(f"\n{Colors.DIM}[Timing]{Colors.RESET}", file=sys.stderr)
            print(ctx.summary(), file=sys.stderr)
        return RulesAnswer(
            text=text,
            citations=extract_citations(text, registry),
            sources=registry.sources,
            conversation=Conversation(messages=messages, sources=registry.sources),
            registry=registry,
            cost_usd=total_cost(usages, model_id),
            tool_calls=tool_calls,
            tokens=count_tokens(usages),
        )

    while True:
        # Call Claude (with or without tools)
        kwargs = {
            "model": model_id,
            "max_tokens": max_tokens,
            "system": system_prompt,
            "messages": messages,
        }
        if use_tools:
            kwargs["tools"] = tools
        elif limit_note is not None:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = {"type": "none"}
        if cache_prompt:
            kwargs["system"], kwargs["messages"] = cache_marked(system_prompt, messages)

        model_turn += 1
        with optional_timing(ctx, f"Model call {model_turn}"):
            response = client.messages.create(**kwargs)
        usages.append(response.usage)

        # Process response content blocks
        text_response = ""
        tool_uses = []

        for block in response.content:
            if block.type == "text":
                text_response += block.text
                # In verbose mode, show reasoning if there are also tool calls
                if verbose and response.stop_reason == "tool_use":
                    print(f"{Colors.MAGENTA}[Reasoning] {block.text}{Colors.RESET}", file=sys.stderr)
            elif block.type == "tool_use":
                tool_uses.append(block)

        # If no tool use, we're done
        if response.stop_reason != "tool_use" or not tool_uses:
            messages.append({"role": "assistant", "content": content_to_dicts(response.content)})
            return finish(text_response)

        # Check tool call limit
        if tool_calls >= max_tool_calls:
            print(f"{Colors.RED}[Warning] Reached max tool calls ({max_tool_calls}), asking for an answer from the rules retrieved{Colors.RESET}", file=sys.stderr)
            # Close out the unanswered tool calls (so the history stays valid
            # for a follow-up) and give the judge one last turn, without
            # tools, to answer from what it already has.
            messages.append({"role": "assistant", "content": content_to_dicts(response.content)})
            closing = tool_limit_results(tool_uses)
            if limit_note is not None:
                # Sonnet answered a bare tool-less turn with only a thinking block
                closing.append({"type": "text", "text": limit_note})
            messages.append({"role": "user", "content": closing})
            use_tools = False
            continue

        # Process tool calls
        tool_results = []
        for tool_use in tool_uses:
            if tool_use.name == "search_rules":
                query = tool_use.input.get("query", "")
                tool_calls += 1
                print(f"{Colors.CYAN}[Search {tool_calls}]{Colors.RESET} \"{query}\"", file=sys.stderr)

                # Execute the search with deduplication
                with optional_timing(ctx, f"Tool: search_rules"):
                    search_results, new_ids, _ = execute_search(
                        query, store, n_results=n_results,
                        rerank=rerank, verbose=verbose,
                        seen_ids=seen_ids, reranker_model=reranker_model,
                        original_query=question, registry=registry,
                    )
                seen_ids.update(new_ids)

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tool_use.id,
                    "content": search_results
                })

            elif tool_use.name in tool_handlers:
                tool_calls += 1
                print(f"{Colors.CYAN}[{tool_use.name} {tool_calls}]{Colors.RESET} "
                      f"{Colors.DIM}{tool_use.input}{Colors.RESET}", file=sys.stderr)
                with optional_timing(ctx, f"Tool: {tool_use.name}"):
                    try:
                        content = tool_handlers[tool_use.name](tool_use.input, registry)
                        is_error = False
                    except Exception as e:  # a bad argument should not end the answer
                        content, is_error = f"Error: {e}", True
                result_block = {"type": "tool_result", "tool_use_id": tool_use.id, "content": content}
                if is_error:
                    result_block["is_error"] = True
                tool_results.append(result_block)

            elif tool_use.name == "follow_link":
                url = tool_use.input.get("url", "")
                tool_calls += 1
                print(f"{Colors.CYAN}[Follow link {tool_calls}]{Colors.RESET} {url}", file=sys.stderr)

                # Resolve the link
                with optional_timing(ctx, f"Tool: follow_link"):
                    result = store.resolve_link(url)

                if "error" in result:
                    print(f"  {Colors.RED}Error: {result['error']}{Colors.RESET}", file=sys.stderr)
                    content = format_link_error(result)
                else:
                    print(f"  {Colors.YELLOW}-> {result['title']}{Colors.RESET} {Colors.DIM}({result['source_name']}){Colors.RESET}", file=sys.stderr)
                    # Format similar to search results
                    content = format_followed_section(result, registry)

                    # Check for duplicate and track
                    result_id = result.get("id")
                    if result_id:
                        if result_id in seen_ids:
                            content = f"*This section was already retrieved*\n\n{content}"
                        else:
                            seen_ids.add(result_id)

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tool_use.id,
                    "content": content
                })

            else:
                # Every tool_use needs a tool_result or the next request is rejected
                tool_results.append({"type": "tool_result", "tool_use_id": tool_use.id, "is_error": True,
                                     "content": f"Unknown tool {tool_use.name}."})

        if limit_note is not None and tool_results:
            left = max(max_tool_calls - tool_calls, 0)
            tool_results.append({"type": "text", "text": f"[{left} tool call(s) left for this request]"})

        # Add assistant response and tool results to messages (as plain dicts,
        # so the conversation handed back is JSON-serializable)
        messages.append({"role": "assistant", "content": content_to_dicts(response.content)})
        messages.append({"role": "user", "content": tool_results})


def cache_marked(system_prompt: str, messages: list[dict]) -> tuple[list[dict], list[dict]]:
    """System prompt and history with prompt-cache breakpoints, for one request.

    Marks the system prompt and the last block of the last message. The
    stored history is not changed (a marker left in it would pile up past
    the four-breakpoint limit), so the last message and its block are copied.
    """
    system = [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}]
    if not messages:
        return system, messages
    last = dict(messages[-1])
    content = last["content"]
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    content = [dict(b) for b in content]
    for block in reversed(content):
        # thinking blocks cannot carry a breakpoint
        if block.get("type") not in ("thinking", "redacted_thinking"):
            block["cache_control"] = {"type": "ephemeral"}
            break
    last["content"] = content
    return system, messages[:-1] + [last]


def format_citations(citations: list[dict]) -> str:
    """Plain-text list of cited sources for the terminal."""
    if not citations:
        return ""
    lines = ["Sources cited:"]
    for c in citations:
        where = f" > {c['heading']}" if c.get("heading") else ""
        lines.append(f"  [S{c['n']}] {c['title']}{where} ({c['name']}) {c['url']}")
    return "\n".join(lines) + "\n"


def interactive_mode(
    n_results: int = 5,
    model: str = "sonnet",
    rerank: bool = True,
    use_tools: bool = True,
    verbose: bool = False,
    reranker_model: str | None = None,
    timing: bool = False
):
    """Run in interactive mode, answering questions until user quits.

    Args:
        n_results: Number of relevant sections to retrieve
        model: Model to use ('sonnet' or 'opus')
        rerank: Whether to use cross-encoder reranking
        use_tools: Whether to allow model to issue additional searches
        verbose: Whether to print debug info
        reranker_model: Reranker model to use (default: jev)
        timing: Whether to show timing breakdown for operations
    """
    print("Pathfinder 1e Rules Lawyer")
    if use_tools:
        print("(Model can issue additional searches as needed)")
    print("Ask any rules question. After a ruling, further questions are follow-ups in the same")
    print("conversation; type 'new' to start a fresh one. Type 'quit' or 'exit' to stop.\n")

    # One store for the whole session; its index loads are per instance.
    store = RulesVectorStore()
    store.warmup()

    conversation: Conversation | None = None

    while True:
        try:
            question = input("Follow-up: " if conversation else "Question: ").strip()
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
            answer = answer_rules_question(
                question, n_results=n_results, model=model,
                rerank=rerank, use_tools=use_tools, verbose=verbose,
                reranker_model=reranker_model, timing=timing, store=store,
                conversation=conversation,
            )
            conversation = answer.conversation
            print(f"\n{answer.text}\n")
            print(format_citations(answer.citations))
        except Exception as e:
            print(f"{Colors.RED}Error: {e}{Colors.RESET}\n", file=sys.stderr)
