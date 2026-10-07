"""Unit tests for exact title/subheading matching and subheading-guided passages."""

import json
from unittest.mock import MagicMock, patch

import pytest

from pfruleslawyer.search.vector_store import RulesVectorStore


def _make_store(tmp_path, title_index, subheading_index=None, keyword_index=None):
    config_path = tmp_path / "preprocess_config.json"
    with open(config_path, "w") as f:
        json.dump({"disambiguation_rules": {}, "category_weights": {}}, f)
    with patch.object(RulesVectorStore, "__init__", lambda self, **kwargs: None):
        store = RulesVectorStore()
        store._config_path = config_path
        store._category_weights = None
        store._disambiguation_rules = None
        store._keyword_index = keyword_index or {}
        store._subheading_index = subheading_index or {}
        store._title_index = title_index
        store._section_metadata = {}
    return store


class TestLongestNameWins:
    """A shorter title that occurs only inside a longer matched title gets no credit."""

    @pytest.fixture
    def store(self, tmp_path):
        return _make_store(
            tmp_path,
            title_index={
                "freedom": ["spell::freedom"],
                "freedom of movement": ["spell::freedom-of-movement"],
                "movement": ["rules::movement"],
                "shield": ["spell::shield"],
                "shield other": ["spell::shield-other"],
                "terrain": ["rules::terrain"],
            },
            subheading_index={
                "difficult terrain": ["rules::terrain-and-obstacles"],
                "movement": ["rules::movement"],
            },
            keyword_index={"movement": ["rules::movement"]},
        )

    def test_substring_title_suppressed(self, store):
        matches = store._find_exact_matches("Does Freedom of Movement ignore difficult terrain?")
        assert matches["spell::freedom-of-movement"]["title_matches"] == 1.0
        assert "spell::freedom" not in matches
        # "movement" is both a title and a subheading of the Movement section;
        # neither counts, but its keyword still does.
        assert matches["rules::movement"]["title_matches"] == 0
        assert matches["rules::movement"]["subheading_matches"] == 0
        assert matches["rules::movement"]["keyword_matches"] == 1.0

    def test_separate_occurrence_still_counts(self, store):
        matches = store._find_exact_matches("Does Shield stack with Shield Other?")
        assert matches["spell::shield-other"]["title_matches"] == 1.0
        assert matches["spell::shield"]["title_matches"] == 1.0

    def test_subheading_covers_shorter_title(self, store):
        matches = store._find_exact_matches("What is difficult terrain?")
        assert matches["rules::terrain-and-obstacles"]["subheading_matches"] == 1.0
        assert matches["rules::terrain-and-obstacles"]["subheadings"] == ["difficult terrain"]
        assert "rules::terrain" not in matches

    def test_standalone_title_unchanged(self, store):
        matches = store._find_exact_matches("How does the Shield spell work?")
        assert matches["spell::shield"]["title_matches"] == 1.0
        assert "spell::shield-other" not in matches


class TestPreferMatchedSubheadingPassage:
    """The passage under a subheading the query named replaces the best passage."""

    @pytest.fixture
    def store(self, tmp_path):
        store = _make_store(tmp_path, title_index={})
        store.collection = MagicMock()
        store.collection.get.return_value = {
            "metadatas": [
                {"parent_id": "rules::terrain", "heading": "Terrain and Obstacles", "text": "lead-in"},
                {"parent_id": "rules::terrain", "heading": "Difficult Terrain", "text": "definition"},
                {"parent_id": "rules::terrain", "heading": "Squeezing", "text": "squeeze"},
            ],
            "embeddings": [[1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]],
        }
        store.embedding_fn = lambda texts: [[0.0, 1.0] for _ in texts]
        return store

    def test_replaces_best_passage(self, store):
        results = [{"id": "rules::terrain", "best_passage": "lead-in", "best_passage_heading": "Terrain and Obstacles"}]
        exact = {"rules::terrain": {"subheading_matches": 1.0, "subheadings": ["difficult terrain"]}}
        store._prefer_matched_subheading_passages(results, exact, "difficult terrain")
        assert results[0]["best_passage"] == "definition"
        assert results[0]["best_passage_heading"] == "Difficult Terrain"
        where = store.collection.get.call_args.kwargs["where"]
        assert where == {"parent_id": {"$in": ["rules::terrain"]}}

    def test_sections_own_heading_ignored(self, store):
        """Matching the section's own title heading does not move the passage."""
        results = [{"id": "rules::terrain", "title": "Terrain and Obstacles",
                    "best_passage": "squeeze", "best_passage_heading": "Squeezing"}]
        exact = {"rules::terrain": {"subheading_matches": 1.0, "subheadings": ["terrain and obstacle"]}}
        store._prefer_matched_subheading_passages(results, exact, "terrain and obstacles")
        assert results[0]["best_passage"] == "squeeze"
        store.collection.get.assert_not_called()

    def test_no_subheading_match_leaves_passage(self, store):
        results = [{"id": "rules::terrain", "best_passage": "lead-in", "best_passage_heading": "Terrain and Obstacles"}]
        store._prefer_matched_subheading_passages(results, {}, "terrain")
        assert results[0]["best_passage"] == "lead-in"
        store.collection.get.assert_not_called()

    def test_title_only_section_skipped(self, store):
        results = [{"id": "rules::terrain", "best_passage": None, "best_passage_heading": None}]
        exact = {"rules::terrain": {"subheading_matches": 1.0, "subheadings": ["difficult terrain"]}}
        store._prefer_matched_subheading_passages(results, exact, "difficult terrain")
        assert results[0]["best_passage"] is None
        store.collection.get.assert_not_called()
