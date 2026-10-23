"""Extractive snippet tier for lookup mode: Haiku picks verbatim quotes.

An optional step after the heuristic snippet selection. Claude Haiku reads
the question and the chosen passage of each result and copies out the
sentences that bear on the question, verbatim. It never answers, never
paraphrases: every quote is checked against the passage and dropped if it
is not a substring of it (whitespace and curly quotes aside), so the user
still reads only rules text. Results where nothing qualifies keep their
heuristic snippet.

This adds a model call (about 0.5-1s and well under a cent per lookup), so
it is off by default and toggled per request (``extractive=True``).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

import anthropic

logger = logging.getLogger(__name__)

EXTRACT_MODEL = "claude-haiku-5-5"
# Haiku 5.5 is priced per million tokens for prompts up to 100K tokens.
EXTRACT_PRICING = {"input": 0.10, "output": 0.50}
EXTRACT_MAX_TOKENS = 1024
# Quotes per passage and the length past which a "quote" is a reprint.
EXTRACT_MAX_QUOTES = 2
EXTRACT_MAX_QUOTE_CHARS = 600
# Passages are sent at most this long; the heuristic passage is ~1,400.
EXTRACT_PASSAGE_CHARS = 2000
EXTRACT_TIMEOUT_SECONDS = 20.0

EXTRACT_SYSTEM_PROMPT = (
    "You extract quotations from Pathfinder 1st edition rules text. You are given a "
    "rules question and numbered passages. For each passage, copy out the sentence or "
    "consecutive sentences that most directly bear on the question, exactly as written, "
    "character for character: no paraphrase, no added words, no answer of your own. "
    "Give at most two quotes per passage, each a complete sentence or run of sentences "
    "and at most about 500 characters. Prefer the quote that states the rule the "
    "question is asking about. For each quote, also give its key: the shortest phrase "
    "inside the quote, copied exactly, that states the part of the rule the question "
    "turns on (a clause, not the whole sentence, unless the whole sentence is needed). "
    "If nothing in a passage bears on the question, give an empty list for it. Reply "
    "with JSON only: an object mapping each passage number (as a string) to a list of "
    "objects of the form {\"quote\": \"...\", \"key\": \"...\"}, and nothing else."
)
EXTRACT_USER_TEMPLATE = "Question: {question}\n\n{passages}"
EXTRACT_PASSAGE_TEMPLATE = "[Passage {n}] {label}\n{text}"

# 1:1 character normalization so offsets in the normalized text are offsets in
# the original: curly quotes and dashes to their ASCII cousins.
_NORMALIZE = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


@dataclass
class Extraction:
    """Verbatim quote spans per passage, plus what the call cost.

    ``spans[i]`` are the quotes' character spans in passage ``i``;
    ``keys[i]`` is parallel to it: the span of each quote's key phrase (the
    clause the question turns on), also in passage coordinates, or None
    when the model gave none or it was not verbatim.
    """

    spans: list[list[tuple[int, int]]] = field(default_factory=list)
    keys: list[list[tuple[int, int] | None]] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    failed: bool = False

    @property
    def cost_usd(self) -> float:
        return (self.input_tokens * EXTRACT_PRICING["input"] + self.output_tokens * EXTRACT_PRICING["output"]) / 1_000_000


def locate_quote(quote: str, source: str, max_chars: int = EXTRACT_MAX_QUOTE_CHARS) -> tuple[int, int] | None:
    """Character span of ``quote`` in ``source``, or None if it is not verbatim.

    Exact match first; otherwise whitespace runs and curly quotes are
    allowed to differ, since the model may normalize them. Anything else
    (a changed word, a dropped clause) is rejected, as is a quote longer
    than ``max_chars``.
    """
    quote = quote.strip()
    if not quote or len(quote) > max_chars:
        return None
    idx = source.find(quote)
    if idx >= 0:
        return idx, idx + len(quote)
    norm_source = source.translate(_NORMALIZE)
    words = quote.translate(_NORMALIZE).split()
    pattern = r"\s+".join(re.escape(word) for word in words)
    m = re.search(pattern, norm_source)
    if m is None:
        return None
    return m.start(), m.end()


def parse_quotes(text: str, count: int) -> list[list[tuple[str, str | None]]]:
    """The per-passage ``(quote, key)`` lists in the model's reply.

    Tolerant of prose around the JSON, of a bare string in place of a
    list, and of plain quote strings in place of ``{"quote", "key"}``
    objects (the key is then None).
    """
    m = _JSON_OBJECT_RE.search(text)
    if m is None:
        raise ValueError("no JSON object in reply")
    data = json.loads(m.group(0))
    if not isinstance(data, dict):
        raise ValueError("reply is not an object")
    out: list[list[tuple[str, str | None]]] = []
    for n in range(1, count + 1):
        items = data.get(str(n), [])
        if isinstance(items, (str, dict)):
            items = [items]
        if not isinstance(items, list):
            items = []
        quotes: list[tuple[str, str | None]] = []
        for item in items:
            if isinstance(item, str):
                quotes.append((item, None))
            elif isinstance(item, dict) and isinstance(item.get("quote"), str):
                key = item.get("key")
                quotes.append((item["quote"], key if isinstance(key, str) and key.strip() else None))
        out.append(quotes[:EXTRACT_MAX_QUOTES])
    return out


def format_passages(passages: list[tuple[str, str]]) -> str:
    """Number the (label, text) passages for the prompt."""
    return "\n\n".join(
        EXTRACT_PASSAGE_TEMPLATE.format(n=i, label=label, text=text[:EXTRACT_PASSAGE_CHARS])
        for i, (label, text) in enumerate(passages, 1)
    )


def extract_quotes(
    question: str,
    passages: list[tuple[str, str]],
    client: anthropic.Anthropic | None = None,
) -> Extraction:
    """Ask Haiku for verbatim quotes from each (label, text) passage.

    Returns one list of character spans per passage, in order, with the
    parallel key-phrase spans; a passage the model found nothing in, or
    whose quotes failed verification, gets an empty list. On any API or
    parse failure every list is empty and ``failed`` is set, so callers
    fall back to the heuristic snippet.
    """
    extraction = Extraction(spans=[[] for _ in passages], keys=[[] for _ in passages])
    if not passages:
        return extraction
    try:
        client = client or anthropic.Anthropic(timeout=EXTRACT_TIMEOUT_SECONDS)
        response = client.messages.create(
            model=EXTRACT_MODEL,
            max_tokens=EXTRACT_MAX_TOKENS,
            system=EXTRACT_SYSTEM_PROMPT,
            # Copying sentences needs no deliberation; low effort keeps the
            # call fast. (The pinned SDK predates output_config as a kwarg.)
            extra_body={"output_config": {"effort": "low"}},
            messages=[{
                "role": "user",
                "content": EXTRACT_USER_TEMPLATE.format(question=question, passages=format_passages(passages)),
            }],
        )
        usage = getattr(response, "usage", None)
        extraction.input_tokens = getattr(usage, "input_tokens", 0) or 0
        extraction.output_tokens = getattr(usage, "output_tokens", 0) or 0
        if getattr(response, "stop_reason", None) == "refusal":
            raise RuntimeError("model declined the request")
        text = "".join(block.text for block in response.content if getattr(block, "type", None) == "text")
        quotes = parse_quotes(text, len(passages))
    except Exception as e:
        logger.warning("Extractive snippets failed (%s); keeping heuristic snippets", e)
        extraction.failed = True
        return extraction

    for i, (_label, source) in enumerate(passages):
        kept: list[tuple[tuple[int, int], tuple[int, int] | None]] = []
        for quote, key in quotes[i]:
            span = locate_quote(quote, source)
            if span is None:
                logger.info("Dropped non-verbatim quote for passage %d: %r", i + 1, quote[:80])
                continue
            if any(s <= span[0] < e or s < span[1] <= e for (s, e), _ in kept):
                continue  # overlaps a quote already kept
            key_span = None
            if key:
                # The key must sit inside its quote; located within the quote text
                # and shifted into passage coordinates.
                inner = locate_quote(key, source[span[0]:span[1]])
                if inner is None:
                    logger.info("Dropped non-verbatim key for passage %d: %r", i + 1, key[:80])
                else:
                    key_span = (span[0] + inner[0], span[0] + inner[1])
            kept.append((span, key_span))
        kept.sort()
        extraction.spans[i] = [span for span, _ in kept]
        extraction.keys[i] = [key_span for _, key_span in kept]
    return extraction
