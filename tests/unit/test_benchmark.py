"""Unit tests for the ranking benchmark's case evaluation."""

from cli.benchmark import evaluate_case, find_rank, matches


def result(title: str, source: str) -> dict:
    return {"title": title, "source_name": source}


RESULTS = [
    result("Freedom of Movement", "Spell: Freedom of Movement"),
    result("Freedom", "Spell: Freedom"),
    result("Movement", "Exploration & Movement"),
    result("Terrain and Obstacles", "Combat Rules"),
]


class TestMatching:
    def test_title_is_exact_and_case_insensitive(self):
        assert matches(result("Freedom", "Spell: Freedom"), {"title": "freedom"})
        assert not matches(result("Freedom of Movement", "Spell"), {"title": "Freedom"})

    def test_source_is_substring(self):
        assert matches(result("Freedom", "Spell: Freedom"), {"title": "Freedom", "source": "spell"})
        assert not matches(result("Freedom", "Spell: Freedom"), {"title": "Freedom", "source": "Combat"})

    def test_find_rank_is_one_based_or_none(self):
        assert find_rank(RESULTS, {"title": "Terrain and Obstacles"}) == 4
        assert find_rank(RESULTS, {"title": "Charge"}) is None


class TestEvaluateCase:
    def test_passes_when_expects_in_top_and_rejects_below(self):
        case = {
            "expect": [{"title": "Freedom of Movement", "top": 1},
                       {"title": "Terrain and Obstacles", "top": 5}],
            "reject": [{"title": "Movement"}],
        }
        # Movement (3) is above Terrain (4), so the reject is not below all expects
        ev = evaluate_case(RESULTS, case)
        assert ev["reject"][0]["ok"] is False
        assert ev["passed"] is False
        assert ev["reciprocal_rank"] == 1.0

    def test_reject_absent_is_ok(self):
        case = {"expect": [{"title": "Freedom of Movement"}], "reject": [{"title": "Charge"}]}
        ev = evaluate_case(RESULTS, case)
        assert ev["passed"] is True

    def test_expect_outside_top_fails(self):
        case = {"expect": [{"title": "Terrain and Obstacles"}]}
        ev = evaluate_case(RESULTS, case, top_default=3)
        assert ev["expect"][0]["ok"] is False
        assert ev["passed"] is False
        assert ev["reciprocal_rank"] == 0.25

    def test_missing_expect_has_zero_reciprocal_rank(self):
        ev = evaluate_case(RESULTS, {"expect": [{"title": "Charge"}]})
        assert ev["passed"] is False
        assert ev["reciprocal_rank"] == 0.0
