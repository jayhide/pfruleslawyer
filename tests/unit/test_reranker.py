"""Unit tests for the reranker module, focusing on LLM reranking."""

import pytest
from unittest.mock import MagicMock, patch

from pfruleslawyer.search.reranker import (
    Reranker, RERANKER_MODELS, RERANK_WEIGHT, RETRIEVAL_WEIGHT, sigmoid,
    JEV_NEUTRAL_SCORE, JEV_PASSAGE_EXCERPT_CHARS, JEV_CONTENT_CHARS, DEFAULT_RERANKER,
)



@pytest.fixture(autouse=True)
def _reset_reranker_singletons():
    """Drop the Reranker instances these tests mock so later tests (the lookup
    integration tests use the real ms-marco scorer) do not inherit a MagicMock."""
    yield
    for name in ("ms-marco", "llm-haiku", "jev", "bge-large", "invalid-model"):
        Reranker._instances.pop(name, None)

def make_result(id: str, title: str, description: str = "Test description") -> dict:
    """Create a mock search result."""
    return {
        "id": id,
        "title": title,
        "source_name": "Core Rulebook",
        "description": description,
        "score": 0.8,
    }


class TestExtractScoresFromResponse:
    """Tests for _extract_scores_from_response() method."""

    @pytest.fixture
    def reranker(self):
        """Create a reranker instance for testing static-like methods."""
        # Use ms-marco to avoid LLM initialization
        return Reranker("ms-marco")

    def test_extracts_valid_json(self, reranker):
        """Should extract scores from valid JSON."""
        text = '{"doc_0": 5, "doc_1": 3, "doc_2": 1}'
        scores = reranker._extract_scores_from_response(text, 3)
        assert scores == {"doc_0": 5.0, "doc_1": 3.0, "doc_2": 1.0}

    def test_extracts_json_with_surrounding_text(self, reranker):
        """Should extract JSON from response with surrounding text."""
        text = 'Here are the relevance scores:\n{"doc_0": 4, "doc_1": 2}\nThese ratings are...'
        scores = reranker._extract_scores_from_response(text, 2)
        assert scores == {"doc_0": 4.0, "doc_1": 2.0}

    def test_clamps_scores_to_valid_range(self, reranker):
        """Should clamp scores to 1-5 range."""
        text = '{"doc_0": 10, "doc_1": 0, "doc_2": -1}'
        scores = reranker._extract_scores_from_response(text, 3)
        assert scores["doc_0"] == 5.0  # Clamped from 10
        assert scores["doc_1"] == 1.0  # Clamped from 0
        assert scores["doc_2"] == 1.0  # Clamped from -1

    def test_handles_float_scores(self, reranker):
        """Should handle floating point scores."""
        text = '{"doc_0": 4.5, "doc_1": 2.3}'
        scores = reranker._extract_scores_from_response(text, 2)
        assert scores["doc_0"] == 4.5
        assert scores["doc_1"] == 2.3

    def test_fallback_regex_extraction(self, reranker):
        """Should fall back to regex for malformed JSON."""
        text = 'doc_0: 5\ndoc_1: 3\ndoc_2: 2'
        scores = reranker._extract_scores_from_response(text, 3)
        assert scores == {"doc_0": 5.0, "doc_1": 3.0, "doc_2": 2.0}

    def test_regex_with_quotes(self, reranker):
        """Should handle regex patterns with quoted doc IDs."""
        text = '"doc_0": 4, "doc_1": 2'
        scores = reranker._extract_scores_from_response(text, 2)
        assert scores == {"doc_0": 4.0, "doc_1": 2.0}

    def test_returns_empty_for_no_matches(self, reranker):
        """Should return empty dict when no scores found."""
        text = "I cannot rate these documents."
        scores = reranker._extract_scores_from_response(text, 3)
        assert scores == {}

    def test_ignores_non_doc_keys(self, reranker):
        """Should ignore keys that don't match doc_N pattern."""
        text = '{"doc_0": 5, "document_1": 3, "other": 2}'
        scores = reranker._extract_scores_from_response(text, 2)
        assert "doc_0" in scores
        assert "document_1" not in scores
        assert "other" not in scores


class TestFormatDocForLlm:
    """Tests for _format_doc_for_llm() static method."""

    def test_formats_complete_document(self):
        """Should format document with all fields."""
        result = {
            "title": "Grapple",
            "source_name": "Core Rulebook",
            "description": "Rules for grappling in combat",
        }
        formatted = Reranker._format_doc_for_llm("doc_0", result)
        assert formatted == "[doc_0] Grapple (Core Rulebook)\nRules for grappling in combat"

    def test_handles_missing_fields(self):
        """Should handle missing optional fields."""
        result = {"title": "Test"}
        formatted = Reranker._format_doc_for_llm("doc_0", result)
        assert "[doc_0] Test ()" in formatted


class TestRerankWithLlm:
    """Tests for _rerank_with_llm() method with mocked Anthropic client."""

    def test_successful_reranking(self):
        """Should add rerank_score to results on successful API call."""
        # Clear singleton cache to get fresh instance
        Reranker._instances.pop("llm-haiku", None)

        mock_response = MagicMock()
        mock_response.content = [MagicMock(type="text", text='{"doc_0": 5, "doc_1": 3}')]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response

        with patch("anthropic.Anthropic", return_value=mock_client):
            reranker = Reranker("llm-haiku")
            reranker._anthropic_client = mock_client

            results = [
                make_result("id1", "Grapple"),
                make_result("id2", "Attack of Opportunity"),
            ]

            reranked = reranker._rerank_with_llm("grapple rules", results)

        assert reranked[0]["rerank_score"] == 5.0
        assert reranked[1]["rerank_score"] == 3.0

    def test_api_error_returns_neutral_scores(self):
        """Should return neutral scores (3) on API errors."""
        Reranker._instances.pop("llm-haiku", None)

        mock_client = MagicMock()
        mock_client.messages.create.side_effect = Exception("API Error")

        with patch("anthropic.Anthropic", return_value=mock_client):
            reranker = Reranker("llm-haiku")
            reranker._anthropic_client = mock_client

            results = [
                make_result("id1", "Grapple"),
                make_result("id2", "Attack"),
            ]

            reranked = reranker._rerank_with_llm("grapple rules", results)

        assert reranked[0]["rerank_score"] == 3.0
        assert reranked[1]["rerank_score"] == 3.0

    def test_missing_scores_default_to_neutral(self):
        """Should default missing document scores to 3."""
        Reranker._instances.pop("llm-haiku", None)

        mock_response = MagicMock()
        # Only returns score for doc_0, not doc_1
        mock_response.content = [MagicMock(type="text", text='{"doc_0": 5}')]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response

        with patch("anthropic.Anthropic", return_value=mock_client):
            reranker = Reranker("llm-haiku")
            reranker._anthropic_client = mock_client

            results = [
                make_result("id1", "Grapple"),
                make_result("id2", "Attack"),
            ]

            reranked = reranker._rerank_with_llm("grapple rules", results)

        assert reranked[0]["rerank_score"] == 5.0
        assert reranked[1]["rerank_score"] == 3.0  # Default

    def test_empty_results_returns_empty(self):
        """Should handle empty results list."""
        Reranker._instances.pop("llm-haiku", None)

        with patch("anthropic.Anthropic"):
            reranker = Reranker("llm-haiku")
            reranked = reranker._rerank_with_llm("query", [])

        assert reranked == []


class TestComputeCombinedScores:
    """Tests for _compute_combined_scores() method."""

    @pytest.fixture
    def reranker(self):
        """Create a reranker instance."""
        return Reranker("ms-marco")

    def test_normalizes_scores_with_fixed_range(self, reranker):
        """Should normalize using provided score range."""
        results = [
            {"rerank_score": 5.0, "score": 0.8},
            {"rerank_score": 1.0, "score": 0.6},
        ]

        reranked = reranker._compute_combined_scores(results, score_range=(1.0, 5.0))

        # Score 5 normalizes to 1.0, score 1 normalizes to 0.0
        assert reranked[0]["combined_score"] == pytest.approx(
            RERANK_WEIGHT * 1.0 + RETRIEVAL_WEIGHT * 0.8
        )
        assert reranked[1]["combined_score"] == pytest.approx(
            RERANK_WEIGHT * 0.0 + RETRIEVAL_WEIGHT * 0.6
        )

    def test_sigmoid_normalization_without_range(self, reranker):
        """Cross-encoder logits should be normalized with a sigmoid, not min-max.

        Min-max would give the best candidate 1.0 even when the reranker
        judged everything irrelevant (all logits negative).
        """
        results = [
            {"rerank_score": -6.0, "score": 0.5, "title": "A"},
            {"rerank_score": -10.0, "score": 0.5, "title": "B"},
        ]

        reranked = reranker._compute_combined_scores(results)

        assert reranked[0]["title"] == "A"
        assert reranked[0]["rerank_normalized"] == pytest.approx(sigmoid(-6.0))
        assert reranked[0]["rerank_normalized"] < 0.01  # Nowhere near full credit
        assert reranked[0]["rerank_contribution"] == pytest.approx(RERANK_WEIGHT * sigmoid(-6.0))

    def test_sigmoid_rewards_confident_positive_logits(self, reranker):
        """A strongly positive logit should approach the full rerank weight."""
        results = [{"rerank_score": 5.0, "score": 0.0}]
        reranked = reranker._compute_combined_scores(results)
        assert reranked[0]["rerank_contribution"] == pytest.approx(RERANK_WEIGHT, abs=0.01)

    def test_fixed_range_clamps_out_of_range_scores(self, reranker):
        """Scores outside the fixed range should clamp to [0, 1]."""
        results = [{"rerank_score": 7.0, "score": 0.0}, {"rerank_score": -1.0, "score": 0.0}]
        reranked = reranker._compute_combined_scores(results, score_range=(1.0, 5.0))
        assert reranked[0]["rerank_normalized"] == 1.0
        assert reranked[1]["rerank_normalized"] == 0.0

    def test_sorts_by_combined_score(self, reranker):
        """Should sort results by combined score descending."""
        results = [
            {"rerank_score": 1.0, "score": 0.5, "title": "Low"},
            {"rerank_score": 5.0, "score": 0.5, "title": "High"},
        ]

        reranked = reranker._compute_combined_scores(results, score_range=(1.0, 5.0))

        assert reranked[0]["title"] == "High"
        assert reranked[1]["title"] == "Low"

    def test_uses_weight_getter_when_provided(self, reranker):
        """Should use weight_getter for category-specific weights."""

        def weight_getter(category):
            return 0.8 if category == "Spells" else 0.4

        results = [
            {"rerank_score": 5.0, "score": 0.5, "category": "Spells"},
            {"rerank_score": 5.0, "score": 0.5, "category": "Combat"},
        ]

        reranked = reranker._compute_combined_scores(
            results, weight_getter=weight_getter, score_range=(1.0, 5.0)
        )

        # Spells: 0.8*1.0 + 0.2*0.5 = 0.9
        # Combat: 0.4*1.0 + 0.6*0.5 = 0.7
        spells_result = next(r for r in reranked if r["category"] == "Spells")
        combat_result = next(r for r in reranked if r["category"] == "Combat")
        assert spells_result["combined_score"] == pytest.approx(0.9)
        assert combat_result["combined_score"] == pytest.approx(0.7)

    def test_empty_results_returns_empty(self, reranker):
        """Should handle empty results."""
        reranked = reranker._compute_combined_scores([])
        assert reranked == []


class TestRerankDispatch:
    """Tests for rerank() method dispatch logic."""

    def test_dispatches_to_llm_for_llm_haiku(self):
        """Should use LLM reranking for llm-haiku model."""
        Reranker._instances.pop("llm-haiku", None)

        mock_response = MagicMock()
        mock_response.content = [MagicMock(type="text", text='{"doc_0": 4}')]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response

        with patch("anthropic.Anthropic", return_value=mock_client):
            reranker = Reranker("llm-haiku")
            reranker._anthropic_client = mock_client

            results = [make_result("id1", "Test")]
            reranked = reranker.rerank("query", results)

        # Verify API was called
        mock_client.messages.create.assert_called_once()
        assert reranked[0]["rerank_score"] == 4.0

    def test_dispatches_to_cross_encoder_for_ms_marco(self):
        """Should use cross-encoder for ms-marco model."""
        Reranker._instances.pop("ms-marco", None)

        mock_model = MagicMock()
        mock_model.predict.return_value = [0.9]

        with patch("sentence_transformers.CrossEncoder", return_value=mock_model):
            reranker = Reranker("ms-marco")
            reranker._model = mock_model

            results = [make_result("id1", "Test")]
            reranked = reranker.rerank("query", results)

        # Verify cross-encoder was called
        mock_model.predict.assert_called_once()
        assert reranked[0]["rerank_score"] == pytest.approx(0.9)

    def test_cross_encoder_scores_against_original_question_too(self):
        """When the original question differs, score both and keep the max."""
        Reranker._instances.pop("ms-marco", None)

        mock_model = MagicMock()
        # Two docs x two queries: [q_doc0, q_doc1, orig_doc0, orig_doc1]
        mock_model.predict.return_value = [-4.0, 1.0, 3.0, -2.0]

        with patch("sentence_transformers.CrossEncoder", return_value=mock_model):
            reranker = Reranker("ms-marco")
            reranker._model = mock_model

            results = [make_result("id1", "Doc0"), make_result("id2", "Doc1")]
            reranked = reranker.rerank(
                "somatic component free hand", results,
                original_query="Can I cast a spell while holding a shield?",
            )

        pairs = mock_model.predict.call_args[0][0]
        assert len(pairs) == 4
        assert pairs[0][0] == "somatic component free hand"
        assert pairs[2][0] == "Can I cast a spell while holding a shield?"
        by_title = {r["title"]: r["rerank_score"] for r in reranked}
        assert by_title["Doc0"] == pytest.approx(3.0)
        assert by_title["Doc1"] == pytest.approx(1.0)

    def test_cross_encoder_skips_duplicate_original_query(self):
        """Identical original and search query should not double the pairs."""
        Reranker._instances.pop("ms-marco", None)

        mock_model = MagicMock()
        mock_model.predict.return_value = [0.5]

        with patch("sentence_transformers.CrossEncoder", return_value=mock_model):
            reranker = Reranker("ms-marco")
            reranker._model = mock_model
            reranker.rerank("query", [make_result("id1", "Test")], original_query="query")

        assert len(mock_model.predict.call_args[0][0]) == 1


class TestRerankerModelRegistry:
    """Tests for reranker model registry."""

    def test_llm_haiku_in_registry(self):
        """llm-haiku should be registered."""
        assert "llm-haiku" in RERANKER_MODELS
        assert RERANKER_MODELS["llm-haiku"] == "claude-haiku-4-5"

    def test_invalid_model_raises_error(self):
        """Should raise ValueError for unknown model."""
        Reranker._instances.pop("invalid-model", None)
        with pytest.raises(ValueError, match="Unknown reranker model"):
            Reranker("invalid-model")


class TestRerankWithJev:
    """Tests for _rerank_with_jev() with a mocked TypeSafe client."""

    @staticmethod
    def _make_client(scores_by_title: dict[str, float | tuple[float, float]]):
        """Build a mock client whose nouls depend on the candidate title.

        A single float is returned for both questions; a tuple gives
        (answers, defines) separately.
        """
        client = MagicMock()

        def system_one(state, questions, model):
            score = scores_by_title[state["candidate"]["title"]]
            answers, defines = score if isinstance(score, tuple) else (score, score)
            response = MagicMock()
            response.answers = {
                "answers": MagicMock(noul=answers),
                "defines": MagicMock(noul=defines),
            }
            return response

        client.system_one.side_effect = system_one
        return client

    def test_uses_noul_as_rerank_score(self):
        Reranker._instances.pop("jev", None)
        reranker = Reranker("jev")
        reranker._typesafe_client = self._make_client({"Grapple": 0.9, "Fireball": 0.05})

        results = [make_result("id1", "Grapple"), make_result("id2", "Fireball")]
        reranked = reranker._rerank_with_jev("grapple rules", results)

        assert reranked[0]["rerank_score"] == 0.9
        assert reranked[1]["rerank_score"] == 0.05
        assert reranker._typesafe_client.system_one.call_count == 2

    def test_scores_on_the_higher_of_the_two_questions(self):
        Reranker._instances.pop("jev", None)
        reranker = Reranker("jev")
        reranker._typesafe_client = self._make_client({
            "Freedom of Movement": (0.6, 0.95),
            "Terrain": (0.3, 0.1),
        })

        results = [make_result("id1", "Freedom of Movement"), make_result("id2", "Terrain")]
        reranked = reranker._rerank_with_jev("q", results)

        assert reranked[0]["rerank_score"] == 0.95
        assert reranked[0]["jev_answers"] == 0.6
        assert reranked[0]["jev_defines"] == 0.95
        assert reranked[1]["rerank_score"] == 0.3

    def test_sends_both_questions_in_one_call(self):
        Reranker._instances.pop("jev", None)
        reranker = Reranker("jev")
        reranker._typesafe_client = self._make_client({"Grapple": 0.5})

        reranker._rerank_with_jev("q", [make_result("id1", "Grapple")])

        call = reranker._typesafe_client.system_one.call_args
        assert set(call.kwargs["questions"]) == {"answers", "defines"}

    def test_jev_is_the_default(self):
        assert DEFAULT_RERANKER == "jev"

    def test_falls_back_to_ms_marco_without_api_key(self, monkeypatch):
        Reranker._instances.pop("jev", None)
        Reranker._instances.pop("ms-marco", None)
        monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)

        mock_model = MagicMock()
        mock_model.predict.return_value = [2.0]
        with patch("sentence_transformers.CrossEncoder", return_value=mock_model):
            fallback = Reranker("ms-marco")
            fallback._model = mock_model

            reranker = Reranker("jev")
            reranked = reranker.rerank("query", [make_result("id1", "Grapple")])

        mock_model.predict.assert_called_once()
        assert reranked[0]["rerank_score"] == 2.0
        assert reranker._typesafe_client is None

    def test_failed_call_scores_neutral(self):
        Reranker._instances.pop("jev", None)
        reranker = Reranker("jev")
        client = MagicMock()
        client.system_one.side_effect = RuntimeError("boom")
        reranker._typesafe_client = client

        results = [make_result("id1", "Grapple")]
        reranked = reranker._rerank_with_jev("grapple rules", results)

        assert reranked[0]["rerank_score"] == JEV_NEUTRAL_SCORE

    def test_empty_results_returns_empty(self):
        Reranker._instances.pop("jev", None)
        reranker = Reranker("jev")
        assert reranker._rerank_with_jev("query", []) == []

    def test_rerank_dispatches_to_jev_and_normalizes_identity(self):
        Reranker._instances.pop("jev", None)
        reranker = Reranker("jev")
        reranker._typesafe_client = self._make_client({"Grapple": 0.8})

        results = [make_result("id1", "Grapple")]
        reranked = reranker.rerank("query", results)

        assert reranked[0]["rerank_normalized"] == pytest.approx(0.8)
        assert reranked[0]["combined_score"] == pytest.approx(
            RERANK_WEIGHT * 0.8 + RETRIEVAL_WEIGHT * 0.8
        )


class TestBuildJevState:
    """Tests for the state object sent to Jev."""

    def test_uses_passage_when_section_has_no_content(self):
        result = make_result("id1", "Grapple")
        result["best_passage"] = "As a standard action, you can attempt to grapple a foe."
        result["best_passage_heading"] = "Grapple"
        state = Reranker._build_jev_state("grapple rules", result)

        assert state["question"] == "grapple rules"
        assert "search_query" not in state
        assert state["candidate"]["title"] == "Grapple"
        assert state["candidate"]["source"] == "Core Rulebook"
        assert state["candidate"]["passage_heading"] == "Grapple"
        assert state["candidate"]["passage"].startswith("As a standard action")
        assert "text" not in state["candidate"]

    def test_sends_full_text_when_it_fits(self):
        result = make_result("id1", "Freedom of Movement")
        result["content"] = "# Freedom of Movement\n\nThis spell enables you to move normally."
        result["best_passage"] = "ignored because the whole section fits"
        state = Reranker._build_jev_state("q", result)

        assert state["candidate"]["text"] == result["content"]
        assert "passage" not in state["candidate"]

    def test_long_section_falls_back_to_passage(self):
        result = make_result("id1", "Combat")
        result["content"] = "x" * (JEV_CONTENT_CHARS + 1)
        result["best_passage"] = "Grapple: make a combat maneuver check."
        state = Reranker._build_jev_state("q", result)

        assert "text" not in state["candidate"]
        assert state["candidate"]["passage"] == result["best_passage"]

    def test_long_section_without_passage_sends_truncated_text(self):
        result = make_result("id1", "Big Spell")
        result["content"] = "x" * (JEV_CONTENT_CHARS + 100)
        state = Reranker._build_jev_state("q", result)

        assert len(state["candidate"]["text"]) == JEV_CONTENT_CHARS + 3
        assert state["candidate"]["text"].endswith("...")

    def test_strips_markdown_links(self):
        result = make_result("id1", "Freedom of Movement")
        result["content"] = "**Level** [bard](https://example.com/bard) 4 ![img](https://x/y.png)"
        state = Reranker._build_jev_state("q", result)

        assert state["candidate"]["text"] == "**Level** bard 4 img"

    def test_original_question_becomes_question_and_search_query_kept(self):
        result = make_result("id1", "Grapple")
        state = Reranker._build_jev_state("grapple CMB", result, original_query="How does grappling work?")

        assert state["question"] == "How does grappling work?"
        assert state["search_query"] == "grapple CMB"

    def test_passage_is_truncated(self):
        result = make_result("id1", "Grapple")
        result["best_passage"] = "x" * (JEV_PASSAGE_EXCERPT_CHARS + 100)
        state = Reranker._build_jev_state("q", result)
        assert len(state["candidate"]["passage"]) == JEV_PASSAGE_EXCERPT_CHARS + 3
        assert state["candidate"]["passage"].endswith("...")

    def test_omits_passage_when_absent(self):
        state = Reranker._build_jev_state("q", make_result("id1", "Grapple"))
        assert "passage" not in state["candidate"]
