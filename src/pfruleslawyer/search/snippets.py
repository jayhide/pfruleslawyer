"""Snippet selection for lookup mode: the part of a section worth showing.

Lookup mode returns search results directly, without the judge, so each
result needs an excerpt a reader can scan. The rules, in order:

1. A short section (``SHORT_SECTION_CHARS`` or fewer after cleaning) is
   shown whole.
2. Otherwise the section is re-split into passages and every passage is
   scored against the query with the local ms-marco cross-encoder; the best
   one is the snippet source. The retrieval pipeline only ever looked at
   the passage closest by embedding, which for a long section such as
   Grapple is often not the passage the question is about. Title-only
   sections (spells, feats, items, monsters) have no passage at all and
   get one the same way.
3. A passage over ``SNIPPET_MAX_CHARS`` is cut to the run of consecutive
   sentences that covers the most query terms, with ellipses marking the
   cut ends.

Query terms are matched by lemma (the same normalization the keyword
index uses) and their character spans are returned as ``highlights`` so
the UI can mark them.

The selector changes what is displayed, never the ranking.
"""

from __future__ import annotations

import logging
import re
from typing import Callable

from pfruleslawyer.search.lemmatizer import Lemmatizer
from pfruleslawyer.search.vector_store import split_into_passages, strip_markdown_links

logger = logging.getLogger(__name__)

# Sections at or under this many characters (cleaned) are shown whole.
SHORT_SECTION_CHARS = 900
# Longest snippet shown for a longer section.
SNIPPET_MAX_CHARS = 600
# How many of the top results have their passages rescored. The rest fall
# back to the retrieval's best passage, or the section head.
RESCORE_SECTIONS = 5
# A passage whose text shrinks below this fraction of its length when links
# are stripped is a link list (a table of contents, an index), not rules.
LINK_SOUP_RATIO = 0.5
# How far back a passage that starts mid-paragraph is widened to its
# paragraph start before windowing.
WIDEN_CHARS = 400
# Query lemmas shorter than this are not highlighted ("dc" is kept by the
# exception list below).
MIN_HIGHLIGHT_LEMMA_CHARS = 3
SHORT_LEMMAS_TO_HIGHLIGHT = {"dc", "ac", "hp", "cmb", "cmd", "xp", "gp"}
# Question words the stop list does not cover.
EXTRA_STOPWORDS = {
    "rule", "rules", "work", "works", "mean", "means", "allow", "allows", "let", "lets",
    "take", "get", "use", "count", "still", "also", "like", "way", "thing", "things",
    "happen", "happens", "need", "needs", "able", "say", "says", "mean", "pathfinder",
}

Scorer = Callable[[list[tuple[str, str]]], list[float]]

_HEADING_LINE_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*$", re.MULTILINE)
_ANCHOR_RE = re.compile(r"\s*\{#[^}]+\}")
_MARKDOWN_ESCAPE_RE = re.compile(r"\\(.)")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__", re.DOTALL)
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"“])|\n+")
_SNIPPET_PASSAGE_KEY = "snippet_passage"
_SNIPPET_HEADING_KEY = "snippet_heading"


# ---------------------------------------------------------------------------
# Text cleaning
# ---------------------------------------------------------------------------

def clean_text(text: str) -> str:
    """Markdown passage text as plain text for display.

    Drops heading markers and ``{#anchor}`` ids (inner headings keep their
    text as a line of their own), unwraps links to their text, removes
    bold markers and markdown escapes, and collapses blank-line runs.
    """
    text = _ANCHOR_RE.sub("", text)
    text = _HEADING_LINE_RE.sub(lambda m: m.group(2).strip("* "), text)
    text = strip_markdown_links(text)
    text = _BOLD_RE.sub(lambda m: m.group(1) or m.group(2), text)
    text = _MARKDOWN_ESCAPE_RE.sub(r"\1", text)
    text = _BLANK_LINES_RE.sub("\n\n", text)
    return text.strip()


def drop_leading_heading(text: str, names: list[str | None]) -> str:
    """Remove the markdown heading line ``text`` starts with when it names
    the section or sub-heading the snippet is labelled with.

    The breadcrumb above the snippet already shows that name. A section
    title can carry a qualifier the heading lacks ("Freedom of Movement
    (Su) (Liberator)" for the heading "Freedom of Movement (Su)") or lack
    one the heading has ("Alignment Smite" for "Alignment Smite (Su)"), so
    a prefix match in either direction also counts.
    """
    first, _sep, rest = text.partition("\n")
    m = _HEADING_LINE_RE.match(first)
    if not m:
        return text
    heading_text = _ANCHOR_RE.sub("", m.group(2)).strip("* ").lower()
    for name in names:
        if not name:
            continue
        name = name.strip().lower()
        # "Alignment Smite" for the heading "Alignment Smite (Su)" also counts.
        if name == heading_text or name.startswith(heading_text) or (len(name) >= 4 and heading_text.startswith(name)):
            return rest.lstrip("\n")
    return text


def is_link_soup(text: str, heading: str | None = None) -> bool:
    """True for a table-of-contents or link-list passage."""
    if heading and "table of contents" in heading.lower():
        return True
    stripped = strip_markdown_links(text)
    if len(text) < 100:
        return False
    return len(stripped) / len(text) < LINK_SOUP_RATIO


# ---------------------------------------------------------------------------
# Query terms and highlighting
# ---------------------------------------------------------------------------

def query_lemmas(query: str) -> set[str]:
    """The lemmas of the query's content words."""
    lemmas: set[str] = set()
    for lemma, _start, _end, is_stop in Lemmatizer().lemmatize_with_spans(_MARKDOWN_ESCAPE_RE.sub(r"\1", query)):
        if is_stop or lemma in EXTRA_STOPWORDS:
            continue
        if len(lemma) < MIN_HIGHLIGHT_LEMMA_CHARS and lemma not in SHORT_LEMMAS_TO_HIGHLIGHT:
            continue
        lemmas.add(lemma)
    return lemmas


def highlight_spans(text: str, lemmas: set[str]) -> list[tuple[int, int]]:
    """Character spans of the words in ``text`` whose lemma is in ``lemmas``."""
    if not lemmas:
        return []
    return [
        (start, end)
        for lemma, start, end, _is_stop in Lemmatizer().lemmatize_with_spans(text)
        if lemma in lemmas
    ]


# ---------------------------------------------------------------------------
# Sentence windowing
# ---------------------------------------------------------------------------

def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Character spans of the sentences (or lines) of ``text``, in order."""
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in _SENTENCE_END_RE.finditer(text):
        if m.start() > pos:
            spans.append((pos, m.start()))
        pos = m.end()
    if pos < len(text):
        spans.append((pos, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def select_window(
    text: str, lemmas: set[str], max_chars: int = SNIPPET_MAX_CHARS
) -> tuple[int, int]:
    """The span of ``text`` to show: the run of whole sentences, at most
    ``max_chars`` long, that covers the most distinct query lemmas.

    Ties go to the earliest run. When no sentence matches, the head of the
    text is shown. A single sentence longer than ``max_chars`` (a long table
    row) is cut at a word boundary.
    """
    if len(text) <= max_chars:
        return 0, len(text)

    sentences = sentence_spans(text)
    if not sentences:
        return 0, _word_boundary(text, max_chars)

    hits = highlight_spans(text, lemmas)
    lemma_sets: list[set[str]] = []
    if hits:
        by_lemma = {(s, e): lemma for lemma, s, e, _ in Lemmatizer().lemmatize_with_spans(text) if lemma in lemmas}
        for s, e in sentences:
            lemma_sets.append({lemma for (hs, he), lemma in by_lemma.items() if hs >= s and he <= e})
    else:
        lemma_sets = [set() for _ in sentences]

    best_key: tuple[int, int, int] | None = None
    best = (0, 0)
    for i in range(len(sentences)):
        covered: set[str] = set()
        for j in range(i, len(sentences)):
            start, end = sentences[i][0], sentences[j][1]
            if end - start > max_chars:
                break
            covered |= lemma_sets[j]
            # Prefer more coverage, then the earliest start (the lead-in of
            # a passage reads better than its tail), then more text.
            key = (len(covered), -start, end - start)
            if best_key is None or key > best_key:
                best_key, best = key, (start, end)
    if best_key is None:
        # Even the first sentence alone is too long.
        start = sentences[0][0]
        return start, start + _word_boundary(text[start:], max_chars)
    return best


def _word_boundary(text: str, max_chars: int) -> int:
    """Index at or before ``max_chars`` that ends a word."""
    if len(text) <= max_chars:
        return len(text)
    cut = text.rfind(" ", 0, max_chars)
    return cut if cut > max_chars // 2 else max_chars


# ---------------------------------------------------------------------------
# Passage choice
# ---------------------------------------------------------------------------

def default_scorer(pairs: list[tuple[str, str]]) -> list[float]:
    """Score (query, passage) pairs with the local ms-marco cross-encoder."""
    from pfruleslawyer.search.reranker import Reranker

    model = Reranker("ms-marco")._ensure_model()
    return [float(x) for x in model.predict(pairs)]


def warmup() -> None:
    """Load the cross-encoder so the first lookup does not pay for it."""
    default_scorer([("warmup", "warmup")])


def candidate_passages(result: dict) -> list[dict]:
    """The section's passages, with link lists dropped (unless that is all there is)."""
    content = result.get("content") or ""
    passages = split_into_passages(content) if content else []
    kept = [p for p in passages if not is_link_soup(p["text"], p["heading"])]
    return kept or passages


def widen_to_paragraph(content: str, passage: str) -> str:
    """Extend a passage that starts mid-paragraph back to its paragraph start.

    Hard-split passages can begin in the middle of a sentence or just after
    a table reference; the enclosing paragraph makes them readable. The
    extension is capped at ``WIDEN_CHARS``.
    """
    head = passage.split("\n", 1)[0][:80]
    if not head:
        return passage
    idx = content.find(head)
    if idx <= 0:
        return passage
    before = content[:idx]
    if before.endswith("\n\n"):
        return passage  # already at a paragraph start
    last_line = before.rstrip("\n").rsplit("\n", 1)[-1]
    if before.endswith("\n") and _HEADING_LINE_RE.match(last_line):
        return passage  # directly under a heading
    para_start = before.rfind("\n\n")
    para_start = 0 if para_start < 0 else para_start + 2
    if idx - para_start > WIDEN_CHARS:
        return passage
    prefix = content[para_start:idx]
    if _HEADING_LINE_RE.search(prefix):
        return passage
    return prefix + passage


def choose_passages(
    query: str, results: list[dict], scorer: Scorer | None = None, rescore: int = RESCORE_SECTIONS
) -> None:
    """Pick the passage each result's snippet comes from.

    For the top ``rescore`` results every passage of the section is scored
    against the query and the best wins; it is stored on the result as
    ``snippet_passage`` / ``snippet_heading``. The remaining results keep
    the retrieval's ``best_passage`` when they have one, else their first
    passage. Sections short enough to show whole are skipped.
    """
    pairs: list[tuple[str, str]] = []
    owners: list[tuple[dict, dict]] = []
    for i, result in enumerate(results):
        content = result.get("content") or ""
        if not content or len(clean_text(content)) <= SHORT_SECTION_CHARS:
            continue
        passages = candidate_passages(result)
        if not passages:
            continue
        if i >= rescore or len(passages) == 1:
            fallback = _retrieval_passage(result, passages)
            result[_SNIPPET_PASSAGE_KEY] = fallback["text"]
            result[_SNIPPET_HEADING_KEY] = fallback["heading"]
            continue
        title = result.get("title", "")
        for passage in passages:
            label = f"{title} - {passage['heading']}" if passage["heading"] and passage["heading"] != title else title
            pairs.append((query, f"{label}\n{clean_text(passage['text'])}"))
            owners.append((result, passage))

    if not pairs:
        return
    try:
        scores = (scorer or default_scorer)(pairs)
    except Exception as e:  # the cross-encoder is optional; fall back to retrieval
        logger.warning("Passage rescoring failed (%s); using retrieval passages", e)
        scores = None

    best: dict[int, tuple[float, dict]] = {}
    for k, (result, passage) in enumerate(owners):
        key = id(result)
        if scores is None:
            if key not in best:
                fallback = _retrieval_passage(result, candidate_passages(result))
                best[key] = (0.0, fallback)
            continue
        if key not in best or scores[k] > best[key][0]:
            best[key] = (scores[k], passage)
    for result, _ in owners:
        chosen = best[id(result)][1]
        result[_SNIPPET_PASSAGE_KEY] = chosen["text"]
        result[_SNIPPET_HEADING_KEY] = chosen["heading"]


def _retrieval_passage(result: dict, passages: list[dict]) -> dict:
    """The retrieval's best passage, re-found among the section's passages, else the first."""
    best = result.get("best_passage")
    if best:
        for passage in passages:
            if passage["text"] == best:
                return passage
        return {"text": best, "heading": result.get("best_passage_heading")}
    return passages[0]


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def build_snippet(result: dict, lemmas: set[str], max_chars: int = SNIPPET_MAX_CHARS) -> dict:
    """The snippet record for one result whose passage has been chosen.

    Returns ``text`` (plain), ``heading`` (the sub-heading the snippet sits
    under, or None for the section itself), ``whole_section``,
    ``truncated_start``/``truncated_end`` and ``highlights`` (character
    spans into ``text``).
    """
    content = result.get("content") or ""
    title = result.get("title") or ""
    whole = clean_text(content) if content else ""
    if not content:
        text = (result.get("description") or "").strip()
        return _snippet(text, None, False, False, False, lemmas, source=text)
    if len(whole) <= SHORT_SECTION_CHARS:
        text = clean_text(drop_leading_heading(content, [title]))
        return _snippet(text, None, True, False, False, lemmas, source=text)

    passage = result.get(_SNIPPET_PASSAGE_KEY)
    heading = result.get(_SNIPPET_HEADING_KEY)
    if passage is None:
        fallback = _retrieval_passage(result, candidate_passages(result) or [{"text": content, "heading": None}])
        passage, heading = fallback["text"], fallback["heading"]
    passage = widen_to_paragraph(content, passage)
    if heading == title:
        heading = None
    text = clean_text(drop_leading_heading(passage, [heading, title]))
    start, end = select_window(text, lemmas, max_chars)
    return _snippet(text[start:end], heading, False, start > 0, end < len(text), lemmas, source=text)


def _snippet(text, heading, whole, truncated_start, truncated_end, lemmas, source="") -> dict:
    text = text.strip()
    return {
        "text": text,
        "heading": heading,
        "whole_section": whole,
        "truncated_start": truncated_start,
        "truncated_end": truncated_end,
        "highlights": [list(span) for span in highlight_spans(text, lemmas)],
        # "terms": the highlights are the query's words; "answer": they are
        # the key phrases the extractive tier marked as answering the question.
        "highlight_kind": "terms",
        "extracted": False,
        # The full cleaned passage the snippet was cut from, for the
        # extractive tier; callers drop it before returning the record.
        "source_text": source,
    }


QUOTE_SEPARATOR = " … "


def apply_quotes(
    snippet: dict,
    spans: list[tuple[int, int]],
    lemmas: set[str],
    keys: list[tuple[int, int] | None] | None = None,
) -> dict:
    """Replace a snippet's text with verbatim quotes cut from its source text.

    ``spans`` are character spans into ``snippet["source_text"]``, in order;
    ``keys``, parallel to them, are the key-phrase spans inside each quote
    (or None). With no spans the snippet is returned unchanged. The quotes
    are joined with an ellipsis and the truncation flags say whether the
    source continues before the first or after the last quote. When any
    key phrase is present the highlights are the key phrases, mapped into
    the joined text (``highlight_kind: "answer"``); otherwise they are the
    query terms as usual.
    """
    source = snippet.get("source_text") or ""
    keys = list(keys or [])
    keys += [None] * (len(spans) - len(keys))
    kept = [((s, e), k) for (s, e), k in zip(spans, keys) if 0 <= s < e <= len(source)]
    if not kept:
        return snippet
    pieces: list[str] = []
    answer_spans: list[list[int]] = []
    offset = 0
    for (s, e), key in kept:
        raw = source[s:e]
        quote = raw.strip()
        if not quote:
            continue
        if pieces:
            offset += len(QUOTE_SEPARATOR)
        if key is not None:
            lead = len(raw) - len(raw.lstrip())
            ks = max(0, min(len(quote), key[0] - s - lead))
            ke = max(0, min(len(quote), key[1] - s - lead))
            if ks < ke:
                answer_spans.append([offset + ks, offset + ke])
        pieces.append(quote)
        offset += len(quote)
    text = QUOTE_SEPARATOR.join(pieces)
    if answer_spans:
        highlights, kind = answer_spans, "answer"
    else:
        highlights, kind = [list(span) for span in highlight_spans(text, lemmas)], "terms"
    return {
        **snippet,
        "text": text,
        "whole_section": False,
        "truncated_start": kept[0][0][0] > 0,
        "truncated_end": kept[-1][0][1] < len(source),
        "highlights": highlights,
        "highlight_kind": kind,
        "extracted": True,
    }


def select_snippets(
    query: str,
    results: list[dict],
    scorer: Scorer | None = None,
    rescore: int = RESCORE_SECTIONS,
    max_chars: int = SNIPPET_MAX_CHARS,
) -> list[dict]:
    """Snippets for a list of search results, in the same order.

    ``scorer`` scores (query, passage) pairs; the default is the ms-marco
    cross-encoder. Tests pass a stub.
    """
    lemmas = query_lemmas(query)
    choose_passages(query, results, scorer=scorer, rescore=rescore)
    return [build_snippet(result, lemmas, max_chars=max_chars) for result in results]
