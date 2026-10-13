"""Unit tests for lookup mode (search results with snippets, no judge)."""

from pfruleslawyer.rag.lookup import format_lookup, lookup_rules, mark_primary

PAGE = "https://www.d20pfsrd.com/gamemastering/combat/"


class FakeStore:
    def __init__(self, results):
        self.results = results
        self.calls = []

    def query(self, question, **kwargs):
        self.calls.append((question, kwargs))
        return [dict(r) for r in self.results]


def make_result(title, anchor, body, score, **extra):
    return {
        "id": f"{PAGE}::{anchor}",
        "title": title,
        "description": f"{title} rules",
        "source_file": PAGE,
        "source_name": "Combat Rules",
        "category": "Core Rules",
        "content": f"#### {title} {{#{anchor}}}\n\n{body}",
        "score": score,
        "combined_score": score,
        **extra,
    }


class TestMarkPrimary:
    def test_top_result_is_always_primary(self):
        assert mark_primary([0.1]) == [True]

    def test_gap_rule(self):
        assert mark_primary([1.0, 0.7, 0.59, 0.5], ratio=0.6, cap=4) == [True, True, False, False]

    def test_cap(self):
        assert mark_primary([1.0, 1.0, 1.0], ratio=0.6, cap=2) == [True, True, False]

    def test_empty(self):
        assert mark_primary([]) == []


class TestLookupRules:
    def test_records_carry_source_fields_snippet_and_primary(self):
        store = FakeStore([
            make_result("Grapple", "grapple", "Grappled creatures cannot take a 5-foot step.", 1.0,
                        jev_answers=0.9, jev_defines=0.2),
            make_result("Move Action", "move_action", "A move action lets you move.", 0.3),
        ])
        records = lookup_rules("5-foot step while grappled", store=store, scorer=lambda pairs: [0.0] * len(pairs))

        assert store.calls[0][1]["original_query"] == "5-foot step while grappled"
        assert [r["n"] for r in records] == [1, 2]
        assert records[0]["url"] == f"{PAGE}#grapple"
        assert records[0]["name"] == "Combat Rules"
        assert records[0]["category"] == "Core Rules"
        assert records[0]["snippet"]["text"] == "Grappled creatures cannot take a 5-foot step."
        assert records[0]["snippet"]["whole_section"] is True
        assert records[0]["jev_answers"] == 0.9
        assert [r["primary"] for r in records] == [True, False]

    def test_deep_link_follows_the_snippet_heading(self):
        body = ("Intro. " * 150) + "\n\n##### Pin {#pin}\n\n" + ("Pin body. " * 150)
        store = FakeStore([make_result("Grapple", "grapple", body, 1.0)])

        def scorer(pairs):
            return [1.0 if "Pin" in doc.split("\n", 1)[0] else 0.0 for _q, doc in pairs]

        record = lookup_rules("pin", store=store, scorer=scorer)[0]
        assert record["heading"] == "Pin"
        assert record["url"] == f"{PAGE}#pin"
        assert record["snippet"]["heading"] == "Pin"


class TestFormatLookup:
    def test_primary_results_print_their_snippet_and_others_only_the_link(self):
        store = FakeStore([
            make_result("Grapple", "grapple", "Grappled creatures cannot move.", 1.0),
            make_result("Move Action", "move_action", "A move action lets you move.", 0.2),
        ])
        records = lookup_rules("grappled", store=store, scorer=lambda pairs: [0.0] * len(pairs))
        text = format_lookup(records, color=False)
        assert "1. Grapple (Combat Rules)" in text
        assert "Grappled creatures cannot move." in text
        assert "2. Move Action (Combat Rules)" in text
        assert "A move action lets you move." not in text
