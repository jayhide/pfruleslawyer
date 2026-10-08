"""Rerankers (cross-encoder, LLM, and Jev) for improving search result relevance."""

import json
import logging
import math
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import anthropic

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder

logger = logging.getLogger(__name__)

# Available reranker models
RERANKER_MODELS = {
    "ms-marco": "cross-encoder/ms-marco-MiniLM-L-6-v2",
    "bge-large": "BAAI/bge-reranker-large",
    "llm-haiku": "claude-haiku-4-5",  # LLM-based reranker
    "jev": "jev-latest",  # TypeSafe Jev yes/no probability model
}
DEFAULT_RERANKER = "jev"
# Used in place of the default when TYPESAFE_API_KEY is not set.
FALLBACK_RERANKER = "ms-marco"

# Jev reranker settings. Jev answers one yes/no question per (query, candidate)
# pair and returns the probability of "yes", so each candidate is a separate
# HTTP call (90-190ms each); they are all issued at once, so the rerank
# takes about one round trip rather than three.
JEV_MAX_WORKERS = 30
JEV_TIMEOUT_SECONDS = 30.0
JEV_NEUTRAL_SCORE = 0.5
# A section whose full text fits in this many characters (after stripping
# markdown links) is sent whole; longer sections send their best-matching
# passage, or their head when they have none.
JEV_CONTENT_CHARS = 4000
JEV_PASSAGE_EXCERPT_CHARS = 1500

# The yes/no questions Jev is asked about each candidate, both in one request.
# Keys in the instructions refer to the fields of the state object built by
# Reranker._build_jev_state(). The rerank score is the higher of the two
# probabilities, so a section counts if it either answers the question or
# defines a term the question depends on.
JEV_STATE_PREAMBLE = (
    "The question is about the Pathfinder 1st edition tabletop RPG rules. "
    "The candidate is a section of the rules (its title, source book, summary, "
    "and either its full text or the passage of its text that best matched "
    "the search). "
    "When a search_query is given, it is a sub-question the answerer derived "
    "from the question; the candidate should serve that sub-question. "
)
JEV_ANSWERS_INSTRUCTIONS = (
    JEV_STATE_PREAMBLE
    + "Does the candidate contain the rules text that answers the question?"
)
JEV_ANSWERS_CRITERIA_TRUE = (
    "The candidate states the specific rule, mechanic, value, or definition the "
    "question asks about, or is the canonical entry for the thing the question "
    "names (a specific spell, feat, class feature, condition, or action)."
)
JEV_ANSWERS_CRITERIA_FALSE = (
    "The candidate is merely on the same topic, shares keywords with the "
    "question, or mentions the subject in passing without giving the rule "
    "the question needs. In particular, the candidate is a different spell, "
    "feat, item, or ability whose name merely contains, or is contained in, "
    "the name the question uses."
)
JEV_DEFINES_INSTRUCTIONS = (
    JEV_STATE_PREAMBLE
    + "Does the candidate define a key game term that the question uses?"
)
JEV_DEFINES_CRITERIA_TRUE = (
    "The question uses a specific game term (a named spell, feat, condition, "
    "action, combat maneuver, terrain type, or similar) and the candidate is "
    "the rules entry that defines that term, so answering the question "
    "depends on this candidate's text."
)
JEV_DEFINES_CRITERIA_FALSE = (
    "The candidate does not define any term the question uses; it only uses "
    "such a term, or defines a term the question does not mention. A name "
    "that merely contains, or is contained in, a term the question uses is "
    "a different term."
)

# Prompt template for LLM-based reranking
LLM_RERANK_PROMPT = '''Rate each document's relevance to the user's question on a 1-5 scale:
- 5: Directly answers the question with specific relevant rules
- 4: Highly relevant, contains key information for the question
- 3: Moderately relevant, related topic but may not fully answer
- 2: Tangentially related, mentions some query terms
- 1: Not relevant to the question

## Query
{query}

## Documents
{documents}

Return JSON mapping document IDs to scores:
{{"doc_0": 4, "doc_1": 2, ...}}'''

# Prompt template when original question differs from search query
LLM_RERANK_PROMPT_WITH_ORIGINAL = '''Rate each document's relevance to the user's question on a 1-5 scale:
- 5: Directly answers the question with specific relevant rules
- 4: Highly relevant, contains key information for the question
- 3: Moderately relevant, related topic but may not fully answer
- 2: Tangentially related, mentions some query terms
- 1: Not relevant to the question

## Original Question
{original_query}

## Search Query
{query}

## Documents
{documents}

Return JSON mapping document IDs to scores:
{{"doc_0": 4, "doc_1": 2, ...}}'''

# Legacy constant for backward compatibility
RERANKER_MODEL = RERANKER_MODELS[DEFAULT_RERANKER]

# Reranking weights (must sum to 1.0)
# Higher RERANK_WEIGHT means the reranker has more influence on final ranking
# Higher RETRIEVAL_WEIGHT preserves more of the original semantic + keyword ranking
RERANK_WEIGHT = 0.5
RETRIEVAL_WEIGHT = 0.5

# How many top retrieval candidates are handed to the reranker. The reranker
# can only promote what it sees, so this is deliberately larger than the
# number of results returned.
RERANK_CANDIDATES = 30


def sigmoid(x: float) -> float:
    """Logistic function, used to turn cross-encoder logits into 0-1 scores."""
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


class Reranker:
    """Cross-encoder reranker for improving search result relevance."""

    _instances: dict[str, "Reranker"] = {}
    _model_name: str
    _model: "CrossEncoder | None"
    _anthropic_client: anthropic.Anthropic | None
    _typesafe_client: object | None

    def __new__(cls, model: str = DEFAULT_RERANKER) -> "Reranker":
        """Per-model singleton pattern to avoid loading models multiple times."""
        if model not in RERANKER_MODELS:
            raise ValueError(f"Unknown reranker model: {model}. Available: {list(RERANKER_MODELS.keys())}")
        if model not in cls._instances:
            instance = super().__new__(cls)
            instance._model_name = model
            instance._model = None
            instance._anthropic_client = None
            instance._typesafe_client = None
            cls._instances[model] = instance
        return cls._instances[model]

    def _ensure_model(self) -> "CrossEncoder":
        """Lazy load the cross-encoder model.

        sentence_transformers (and torch behind it) is imported here rather
        than at module load: it costs ~2s of startup and the default Jev
        reranker never needs it.
        """
        if self._model is None:
            from sentence_transformers import CrossEncoder

            model_id = RERANKER_MODELS[self._model_name]
            self._model = CrossEncoder(model_id)
        return self._model

    def _ensure_anthropic_client(self) -> anthropic.Anthropic:
        """Lazy load the Anthropic client."""
        if self._anthropic_client is None:
            self._anthropic_client = anthropic.Anthropic()
        return self._anthropic_client

    def _ensure_typesafe_client(self):
        """Lazy load the TypeSafe client (reads TYPESAFE_API_KEY from the environment)."""
        if self._typesafe_client is None:
            from typesafe_sdk import TypeSafeClient

            self._typesafe_client = TypeSafeClient(timeout=JEV_TIMEOUT_SECONDS)
        return self._typesafe_client

    @staticmethod
    def _extract_rules_content(content: str) -> str:
        """Extract just the rules content, stripping metadata header.

        The indexed content has format:
            Title: ...
            Description: ...
            Keywords: ...

            <actual rules content>

        We strip the header to give the cross-encoder cleaner text.
        """
        if "\n\n" in content:
            parts = content.split("\n\n", 1)
            if len(parts) > 1:
                return parts[1]
        return content

    # Passage excerpt lengths fed to the rerankers. Cross-encoders truncate
    # the document side at their own max length (512 tokens for ms-marco), so
    # the full passage is fine; the LLM prompt lists up to 30 documents, so
    # it gets a shorter excerpt.
    LLM_PASSAGE_EXCERPT_CHARS = 500

    @classmethod
    def _format_doc_for_llm(cls, doc_id: str, result: dict) -> str:
        """Format a document for inclusion in the LLM reranking prompt."""
        source = result.get('source_name', '')
        title = result.get('title', '')
        desc = result.get('description', '')
        text = f"[{doc_id}] {title} ({source})\n{desc}"
        passage = result.get('best_passage')
        if passage:
            heading = result.get('best_passage_heading')
            label = f"Best-matching passage ({heading})" if heading else "Best-matching passage"
            excerpt = passage[:cls.LLM_PASSAGE_EXCERPT_CHARS]
            if len(passage) > cls.LLM_PASSAGE_EXCERPT_CHARS:
                excerpt += "..."
            text += f"\n{label}: {excerpt}"
        return text

    def _extract_scores_from_response(self, text: str, count: int) -> dict[str, float]:
        """Extract document scores from LLM response.

        Args:
            text: Raw LLM response text
            count: Number of documents expected

        Returns:
            Dict mapping doc IDs (e.g., "doc_0") to scores (1-5 scale)
        """
        # Try JSON parsing first
        try:
            # Find JSON object in response
            json_match = re.search(r'\{[^{}]*\}', text)
            if json_match:
                scores = json.loads(json_match.group())
                # Validate and clamp scores
                return {
                    k: max(1, min(5, float(v)))
                    for k, v in scores.items()
                    if k.startswith("doc_")
                }
        except (json.JSONDecodeError, ValueError):
            pass

        # Fallback: regex extraction for patterns like "doc_0": 4 or doc_0: 4
        scores = {}
        pattern = r'"?(doc_\d+)"?\s*:\s*(\d+(?:\.\d+)?)'
        for match in re.finditer(pattern, text):
            doc_id = match.group(1)
            score = max(1, min(5, float(match.group(2))))
            scores[doc_id] = score

        return scores

    def _rerank_with_llm(
        self, query: str, results: list[dict], original_query: str | None = None
    ) -> list[dict]:
        """Rerank results using Claude Haiku LLM.

        Args:
            query: The search query
            results: List of result dicts from vector search
            original_query: The original user question (if different from search query)

        Returns:
            Results with 'rerank_score' added (on 1-5 scale, to be normalized later)
        """
        if not results:
            return results

        # Format documents for the prompt
        doc_texts = []
        for i, result in enumerate(results):
            doc_texts.append(self._format_doc_for_llm(f"doc_{i}", result))
        documents = "\n\n".join(doc_texts)

        # Use prompt with original question if it differs from the search query
        if original_query and original_query != query:
            prompt = LLM_RERANK_PROMPT_WITH_ORIGINAL.format(
                original_query=original_query, query=query, documents=documents
            )
        else:
            prompt = LLM_RERANK_PROMPT.format(query=query, documents=documents)

        try:
            client = self._ensure_anthropic_client()
            response = client.messages.create(
                model=RERANKER_MODELS["llm-haiku"],
                max_tokens=512,
                messages=[{"role": "user", "content": prompt}],
            )

            response_text = "".join(
                block.text for block in response.content if getattr(block, "type", None) == "text"
            )
            scores = self._extract_scores_from_response(response_text, len(results))

            # Add scores to results (default to 3 for missing)
            for i, result in enumerate(results):
                doc_id = f"doc_{i}"
                result["rerank_score"] = scores.get(doc_id, 3.0)

        except Exception as e:
            # Log warning and use neutral scores
            logger.warning(f"LLM reranking failed: {e}")
            print(f"Warning: LLM reranking failed ({e}), using neutral scores", file=sys.stderr)
            for result in results:
                result["rerank_score"] = 3.0

        return results

    _MARKDOWN_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")

    @classmethod
    def _strip_markdown_links(cls, text: str) -> str:
        """Replace ``[text](url)`` links with their text; URLs are noise for Jev."""
        return cls._MARKDOWN_LINK_RE.sub(r"\1", text)

    @staticmethod
    def _truncate(text: str, limit: int) -> str:
        return text if len(text) <= limit else text[:limit] + "..."

    @classmethod
    def _build_jev_state(cls, query: str, result: dict, original_query: str | None = None) -> dict:
        """Build the state object Jev is asked about for one candidate.

        The candidate carries the section's full ``text`` when it fits in
        ``JEV_CONTENT_CHARS``; otherwise the best-matching ``passage`` (long
        embedded sections), or the head of the text (long sections reached by
        title/keyword match only, which have no passage).
        """
        candidate: dict = {
            "title": result.get("title", ""),
            "source": result.get("source_name", ""),
            "description": result.get("description", ""),
        }
        content = cls._strip_markdown_links(result.get("content") or "")
        passage = result.get("best_passage")
        if content and len(content) <= JEV_CONTENT_CHARS:
            candidate["text"] = content
        elif passage:
            heading = result.get("best_passage_heading")
            if heading:
                candidate["passage_heading"] = heading
            candidate["passage"] = cls._truncate(
                cls._strip_markdown_links(passage), JEV_PASSAGE_EXCERPT_CHARS
            )
        elif content:
            candidate["text"] = cls._truncate(content, JEV_CONTENT_CHARS)
        state = {"question": original_query or query, "candidate": candidate}
        if original_query and original_query != query:
            state["search_query"] = query
        return state

    def _rerank_with_jev(
        self, query: str, results: list[dict], original_query: str | None = None
    ) -> list[dict]:
        """Rerank results with TypeSafe's Jev model.

        Each candidate is sent once with two yes/no questions ("does this
        candidate answer the question?" and "does it define a term the
        question uses?"); Jev returns a probability of yes for each, and the
        higher one is the 0-1 rerank score. Calls run concurrently. A failed
        call scores neutral (0.5) rather than failing the search.

        Args:
            query: The search query
            results: List of result dicts from vector search
            original_query: The original user question (if different from search query)

        Returns:
            Results with 'rerank_score' added (0-1 probability)
        """
        if not results:
            return results

        try:
            from typesafe_sdk import Noul, NoulCriteria

            client = self._ensure_typesafe_client()
        except Exception as e:
            logger.warning(f"Jev reranking unavailable: {e}")
            print(f"Warning: Jev reranking unavailable ({e}), using neutral scores", file=sys.stderr)
            for result in results:
                result["rerank_score"] = JEV_NEUTRAL_SCORE
            return results

        questions = {
            "answers": Noul(
                instructions=JEV_ANSWERS_INSTRUCTIONS,
                criteria=NoulCriteria(
                    true=JEV_ANSWERS_CRITERIA_TRUE, false=JEV_ANSWERS_CRITERIA_FALSE
                ),
            ),
            "defines": Noul(
                instructions=JEV_DEFINES_INSTRUCTIONS,
                criteria=NoulCriteria(
                    true=JEV_DEFINES_CRITERIA_TRUE, false=JEV_DEFINES_CRITERIA_FALSE
                ),
            ),
        }
        model = RERANKER_MODELS["jev"]

        def score_one(result: dict) -> dict[str, float] | None:
            state = self._build_jev_state(query, result, original_query)
            try:
                response = client.system_one(state=state, questions=questions, model=model)
                return {key: float(response.answers[key].noul) for key in questions}
            except Exception as e:
                logger.warning(f"Jev call failed for {result.get('title')!r}: {e}")
                return None

        workers = min(JEV_MAX_WORKERS, len(results))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            answers = list(pool.map(score_one, results))

        if all(a is None for a in answers):
            print("Warning: every Jev reranking call failed, using neutral scores", file=sys.stderr)

        for result, nouls in zip(results, answers):
            if nouls is None:
                result["rerank_score"] = JEV_NEUTRAL_SCORE
                continue
            # Keep the per-question probabilities for debugging, and score on
            # the better of the two.
            result["jev_answers"] = nouls["answers"]
            result["jev_defines"] = nouls["defines"]
            result["rerank_score"] = max(nouls.values())
        return results

    def _compute_combined_scores(
        self,
        results: list[dict],
        weight_getter: "callable[[str], float] | None" = None,
        score_range: tuple[float, float] | None = None,
    ) -> list[dict]:
        """Normalize rerank scores to 0-1 and compute combined scores.

        Normalization is absolute, not relative to the candidate set:

        - With ``score_range`` (LLM and Jev rerankers), scores are scaled
          linearly from that fixed range.
        - Without it (cross-encoders), the raw logit is passed through a
          sigmoid. ms-marco and bge rerankers emit logits where >0 means
          "relevant", so this yields a calibrated probability.

        A min-max over the candidates was used previously, which always handed
        the best candidate a full score even when the reranker judged every
        candidate irrelevant.

        Args:
            results: Results with 'rerank_score' already set
            weight_getter: Optional callable for category-specific weights
            score_range: Optional (min, max) for linear normalization.

        Returns:
            Results sorted by combined_score
        """
        if not results:
            return results

        if score_range is not None:
            min_score, max_score = score_range
            range_diff = max_score - min_score if max_score != min_score else 1.0

            def normalize(score: float) -> float:
                return min(1.0, max(0.0, (score - min_score) / range_diff))
        else:
            normalize = sigmoid

        for result in results:
            normalized_rerank = normalize(result["rerank_score"])
            result["rerank_normalized"] = normalized_rerank

            # Get category-specific rerank weight or use global default
            if weight_getter:
                category = result.get("category", "Uncategorized")
                rerank_weight = weight_getter(category)
            else:
                rerank_weight = RERANK_WEIGHT
            retrieval_weight = 1.0 - rerank_weight

            # Combine with retrieval score (weighted average)
            retrieval_score = result.get("score", 0.5)
            result["rerank_contribution"] = rerank_weight * normalized_rerank
            result["retrieval_contribution"] = retrieval_weight * retrieval_score
            result["combined_score"] = result["rerank_contribution"] + result["retrieval_contribution"]

        return sorted(results, key=lambda x: x["combined_score"], reverse=True)

    def rerank(
        self,
        query: str,
        results: list[dict],
        weight_getter: "callable[[str], float] | None" = None,
        original_query: str | None = None
    ) -> list[dict]:
        """Rerank results using cross-encoder or LLM relevance scores.

        Scores title + description + keywords plus the best-matching passage
        of each section, so long sections are judged on their relevant part.

        Args:
            query: The search query
            results: List of result dicts from vector search
            weight_getter: Optional callable that takes a category name and returns
                          the rerank_weight for that category. If None, uses global
                          RERANK_WEIGHT constant.
            original_query: The original user question. When it differs from the
                           search query, the LLM and Jev rerankers see both,
                           and the cross-encoders score each document against
                           both and keep the higher score.

        Returns:
            Results sorted by relevance score, with
            'rerank_score' added to each result
        """
        if not results:
            return results

        if self._model_name == "llm-haiku":
            # LLM-based reranking
            results = self._rerank_with_llm(query, results, original_query=original_query)
            # LLM scores are 1-5, normalize using fixed range
            return self._compute_combined_scores(results, weight_getter, score_range=(1.0, 5.0))
        elif self._model_name == "jev":
            if self._typesafe_client is None and not os.environ.get("TYPESAFE_API_KEY"):
                # No key: use the local cross-encoder rather than neutral scores.
                if not getattr(self, "_warned_no_key", False):
                    self._warned_no_key = True
                    logger.warning("TYPESAFE_API_KEY not set; falling back to %s reranker", FALLBACK_RERANKER)
                    print(f"Warning: TYPESAFE_API_KEY not set, using {FALLBACK_RERANKER} reranker", file=sys.stderr)
                return Reranker(FALLBACK_RERANKER).rerank(
                    query, results, weight_getter=weight_getter, original_query=original_query
                )
            # Jev returns a 0-1 probability already
            results = self._rerank_with_jev(query, results, original_query=original_query)
            return self._compute_combined_scores(results, weight_getter, score_range=(0.0, 1.0))
        else:
            # Cross-encoder reranking
            model = self._ensure_model()

            # Build document texts for the cross-encoder.
            # Source name + title + description gives clean, focused text; the
            # keyword list is appended because large sections have generic
            # descriptions. The best-matching passage (when the section was
            # reached by semantic search) supplies the actual rules text, so
            # the reranker judges the relevant part of a long section rather
            # than its summary.
            doc_texts = []
            for result in results:
                source = result.get('source_name', '')
                title = result.get('title', '')
                desc = result.get('description', '')
                keywords = result.get('keywords', '')
                doc_text = f"{title} ({source}) - {desc}"
                if keywords:
                    doc_text = f"{doc_text} Keywords: {keywords}"
                passage = result.get('best_passage')
                if passage:
                    doc_text = f"{doc_text}\n{passage}"
                doc_texts.append(doc_text)

            # Score against the search query, and also against the original
            # question when it differs (LLM-generated sub-queries are often
            # terse keyword strings that cross-encoders handle poorly).
            queries = [query]
            if original_query and original_query != query:
                queries.append(original_query)
            pairs = [(q, doc) for q in queries for doc in doc_texts]

            # Get relevance scores (logits) from cross-encoder
            scores = [float(x) for x in model.predict(pairs)]

            # Keep the best score per document across the query variants
            n = len(doc_texts)
            for i, result in enumerate(results):
                result["rerank_score"] = max(scores[i + k * n] for k in range(len(queries)))

            # Compute combined scores (sigmoid-normalized)
            return self._compute_combined_scores(results, weight_getter)
