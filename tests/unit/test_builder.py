"""Unit tests for builder mode (rag.builder) with a fake options index and client."""

from unittest.mock import MagicMock, patch

import pytest

from pfruleslawyer.rag.builder import (
    BUILDER_LIMIT_NOTE,
    base_attack_bonus,
    build_character,
    check_build_legality,
    make_tool_handlers,
    parse_builds,
    prerequisite_groups,
)
from pfruleslawyer.rag.rules_lawyer import SourceRegistry, cache_marked
from tests.unit.test_conversation import FakeBlock, make_client, response, text_block

FEATS = {
    "Point-Blank Shot": None,
    "Precise Shot": "Point-Blank Shot.",
    "Rapid Shot": "Dex 13, Point-Blank Shot.",
    "Improved Precise Shot": "Dex 19, Point-Blank Shot, Precise Shot, base attack bonus +11.",
    "Expert Sniper": "Stealth 3 ranks.",
    "Weapon Focus": "Proficiency with selected weapon, base attack bonus +1.",
    "Lunge": "Weapon Focus or base attack bonus +6.",
    "Improved Unarmed Strike": None,
    "Jabbing Style": "Improved Unarmed Strike; base attack bonus +6, brawler’s flurry class feature, or flurry of blows class feature.",
    "Combat Expertise": "Int 13.",
    "Dirty Fighting": None,
    "Improved Dirty Trick": "Int 13, Combat Expertise.",
}


class FakeIndex:
    """find() over a few feats, as OptionsIndex.find returns records."""

    def __init__(self):
        from pfruleslawyer.search.option_facets import parse_prerequisites
        self.records = {
            name: {"id": f"u::{name}", "title": name, "kind": "feat", "prerequisites": pre,
                   "prereq_facets": parse_prerequisites(pre), "summary": f"{name} summary."}
            for name, pre in FEATS.items()
        }
        # keyed by title here; OptionsIndex keys by section id
        self.records["Dirty Fighting"]["counts_as"] = ["Combat Expertise"]

    def find(self, name, kind=None):
        from pfruleslawyer.search.options import _strip_paren, normalize_name
        key = normalize_name(_strip_paren(name))
        return [r for t, r in self.records.items() if normalize_name(t) == key]

    def search(self, query, **kw):
        self.last_search = (query, kw)
        return [dict(self.records["Expert Sniper"], distance=0.2)]

    def feat_chain(self, name):
        return None


def build(*levels, cls="slayer"):
    return {"name": "b", "class": cls,
            "levels": [{"level": i + 1, "feats": [{"name": f} if isinstance(f, str) else f for f in feats]}
                       for i, feats in enumerate(levels)]}


class TestLegality:
    def test_legal_chain(self):
        b = build(["Point-Blank Shot"], [], ["Precise Shot", "Rapid Shot"], [], ["Expert Sniper"])
        assert check_build_legality(b, FakeIndex())["problems"] == []

    def test_feat_before_its_prerequisite(self):
        b = build(["Precise Shot"], [], ["Point-Blank Shot"])
        problems = check_build_legality(b, FakeIndex())["problems"]
        assert problems == ["level 1: Precise Shot needs Point-Blank Shot first"]

    def test_alternatives_need_only_one(self):
        # "Weapon Focus or base attack bonus +6"
        assert check_build_legality(build(["Weapon Focus", "Lunge"]), FakeIndex())["problems"] == []
        problems = check_build_legality(build(["Lunge"]), FakeIndex())["problems"]
        assert problems == ["level 1: Lunge needs Weapon Focus first or BAB +6 (has +1)"]

    def test_same_level_order_counts(self):
        assert check_build_legality(build(["Point-Blank Shot", "Precise Shot"]), FakeIndex())["problems"] == []

    def test_bab_ranks_and_unknown_feats(self):
        levels = [["Point-Blank Shot", "Precise Shot"]] + [[]] * 9 + [["Improved Precise Shot"]]
        # a 3/4 BAB class has +8 at 11th level
        problems = check_build_legality(build(*levels, cls="rogue"), FakeIndex())["problems"]
        assert problems == ["level 11: Improved Precise Shot needs BAB +11 (has +8)"]
        problems = check_build_legality(build(["Expert Sniper", "Made Up Feat"]), FakeIndex())["problems"]
        assert "level 1: Expert Sniper needs Stealth 3 ranks" in problems
        assert "level 1: Made Up Feat is not an indexed feat" in problems

    def test_semicolon_then_or_list_is_one_group(self):
        assert prerequisite_groups("Improved Unarmed Strike; base attack bonus +6, brawler's flurry, or flurry of blows.") == [
            ["Improved Unarmed Strike"], ["base attack bonus +6", "brawler's flurry", "flurry of blows"]]
        # the class-feature alternative cannot be judged, so the BAB is not enforced
        assert check_build_legality(build(["Improved Unarmed Strike"], ["Jabbing Style"]), FakeIndex())["problems"] == []

    def test_feats_granted_by_class_features_count(self):
        b = build([], cls="brawler")
        b["levels"] = [{"level": 1, "class_features": ["Improved Unarmed Strike (bonus feat)"], "feats": []},
                       {"level": 2, "feats": [{"name": "Jabbing Style"}]}]
        assert check_build_legality(b, FakeIndex())["problems"] == []

    def test_counts_as_satisfies_prerequisites(self):
        assert check_build_legality(build(["Dirty Fighting"], ["Improved Dirty Trick"]), FakeIndex())["problems"] == []
        assert check_build_legality(build(["Improved Dirty Trick"]), FakeIndex())["problems"] == [
            "level 1: Improved Dirty Trick needs Combat Expertise first"]

    def test_ignored_prereqs(self):
        b = build([{"name": "Precise Shot", "via": "ranger combat style", "ignores_prereqs": True}])
        assert check_build_legality(b, FakeIndex())["problems"] == []

    def test_helpers(self):
        assert prerequisite_groups("A or B, C; D.") == [["A", "B"], ["C"], ["D"]]
        assert base_attack_bonus("fighter", 7) == 7
        assert base_attack_bonus("wizard", 7) == 3
        assert base_attack_bonus("slayer", 7) == 7
        assert base_attack_bonus("bard", 8) == 6


class TestParseBuilds:
    def test_last_json_block_is_the_builds(self):
        text = 'Survey [S1].\n\n```json\n{"x": 1}\n```\n\nMore.\n\n```json\n{"builds": [{"name": "A"}, "junk"]}\n```\n'
        survey, builds = parse_builds(text)
        assert builds == [{"name": "A"}]
        assert survey.endswith("More.") and '"builds"' not in survey and '{"x": 1}' in survey

    def test_no_block(self):
        assert parse_builds("Only a survey.") == ("Only a survey.", None)
        assert parse_builds("```json\n{broken\n```")[1] is None


class TestToolHandlers:
    def handlers(self):
        store = MagicMock()
        store._load_sections.return_value = {
            "u::Expert Sniper": {"title": "Expert Sniper", "source_name": "Feat: Expert Sniper",
                                 "source_file": "https://x/expert-sniper/", "content": "# Expert Sniper\n\nBenefit."},
        }
        return make_tool_handlers(FakeIndex(), store)

    def test_get_option_registers_a_numbered_source(self):
        registry = SourceRegistry()
        out = self.handlers()["get_option"]({"names": ["Expert Sniper", "Nonexistent"]}, registry)
        assert "# SOURCE 1: Expert Sniper (from Feat: Expert Sniper)" in out
        assert 'No option named "Nonexistent"' in out
        assert registry.get(1)["url"] == "https://x/expert-sniper/"

    def test_search_marks_options_already_read(self):
        h = self.handlers()
        registry = SourceRegistry()
        h["get_option"]({"names": ["Expert Sniper"]}, registry)
        rows = h["search_options"]({"query": "sniping", "kind": "feat", "n": 5}, registry)
        assert rows.startswith("1. Expert Sniper [feat] (already read)")


class TestCacheMarked:
    def test_marks_system_and_last_block_without_touching_history(self):
        messages = [{"role": "user", "content": "q"},
                    {"role": "assistant", "content": [{"type": "text", "text": "a"}, {"type": "thinking", "thinking": ""}]}]
        system, marked = cache_marked("sys", messages)
        assert system == [{"type": "text", "text": "sys", "cache_control": {"type": "ephemeral"}}]
        # thinking blocks cannot carry the breakpoint; the text block before it does
        assert marked[-1]["content"][0]["cache_control"] == {"type": "ephemeral"}
        assert "cache_control" not in messages[-1]["content"][0]
        _, marked = cache_marked("sys", messages[:1])
        assert marked[0]["content"] == [{"type": "text", "text": "q", "cache_control": {"type": "ephemeral"}}]


@pytest.fixture
def quiet():
    with patch("sys.stderr"):
        yield


def option_call(id, names):
    return FakeBlock(type="tool_use", id=id, name="get_option", input={"names": names})


class TestBuildCharacter:
    def store(self):
        store = MagicMock()
        store._load_sections.return_value = {
            "u::Expert Sniper": {"title": "Expert Sniper", "source_name": "Feat: Expert Sniper",
                                 "source_file": "https://x/es/", "content": "# Expert Sniper\n\nBenefit."},
        }
        return store

    def test_survey_builds_and_citations(self, quiet):
        final = ('**Expert Sniper**: smaller penalty [S1].\n\n```json\n{"builds": [{"name": "Sniper", "class": "slayer", '
                 '"levels": [{"level": 1, "feats": [{"name": "Point-Blank Shot"}]}]}]}\n```')
        client = make_client([response([option_call("t1", ["Expert Sniper"])], stop_reason="tool_use"),
                              response([text_block(final)])])
        store = self.store()
        answer = build_character("sniper", store=store, options=FakeIndex(), client=client)
        assert answer.text == "**Expert Sniper**: smaller penalty [S1]."
        assert [b["name"] for b in answer.builds] == ["Sniper"]
        assert [c["title"] for c in answer.citations] == ["Expert Sniper"]
        store.query.assert_not_called()  # no initial rules search
        first = client.messages.create.call_args_list[0].kwargs
        assert {t["name"] for t in first["tools"]} >= {"search_options", "get_option", "feat_chain", "search_rules"}
        assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
        # the tool result batch says how many calls remain
        second = client.messages.create.call_args_list[1].kwargs["messages"]
        assert second[-1]["content"][-1]["text"].startswith("[19 tool call(s) left")

    def test_limit_keeps_tools_with_tool_choice_none(self, quiet):
        turns = [response([option_call(f"t{i}", ["Expert Sniper"])], stop_reason="tool_use") for i in range(3)]
        turns.append(response([text_block("Survey only.")]))
        client = make_client(turns)
        answer = build_character("sniper", store=self.store(), options=FakeIndex(), client=client, max_tool_calls=2)
        last = client.messages.create.call_args.kwargs
        assert last["tool_choice"] == {"type": "none"} and last["tools"]
        closing = answer.conversation.messages[-2]["content"]
        assert closing[0]["type"] == "tool_result" and closing[-1] == {"type": "text", "text": BUILDER_LIMIT_NOTE}
        assert answer.builds_unparsed and answer.text == "Survey only."
