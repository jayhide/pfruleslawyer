"""Unit tests for the character options index: facets, filters, feat graph (no index needed)."""

import json

import pytest

from pfruleslawyer.search.option_facets import (
    archetype_class,
    effect_text,
    item_slot,
    option_record,
    parse_prerequisites,
    parse_price_gp,
    racial_trait_race,
    spell_levels,
    spell_unlock_level,
)
from pfruleslawyer.search.options import (
    OptionsIndex,
    build_feat_graph,
    class_variants,
    format_row,
    metadata_for,
    normalize_name,
    where_clause,
)

FEAT = """# Expert Sniper (Combat)

Your quick ranged attacks make you difficult to locate.

**Prerequisite(s)**: [Stealth](https://www.d20pfsrd.com/skills/stealth) 3 ranks.

**Benefit(s)**: You reduce the penalty on your [Stealth](https://www.d20pfsrd.com/skills/stealth) checks to stay hidden while sniping by 10.

**Normal**: You take a –20 penalty on Stealth checks to stay hidden while sniping.
"""

SPELL = """# Abeyance

**School** [abjuration](https://x/magic#TOC-Abjuration); **Level** [cleric](https://x/c/) 2, [sorcerer/wizard](https://x/w) 3, [paladin](https://x/p) 2

CASTING

**Casting Time** 1 minute

DESCRIPTION

Abeyance suppresses the effects of a single curse on a creature.
"""

ITEM = """# Abjurant Salt

**Aura** moderate [abjuration](https://x); **CL** 9th; **Weight** 1 lb.; **Slot** none; **Price** 600 gp

DESCRIPTION

Carried in a tube of beaten silver, this salt is a defense against evil conjurers.

CONSTRUCTION REQUIREMENTS

**Feats** Craft Wondrous Item; **Cost** 300 gp
"""


def section(title, category, content, url="https://www.d20pfsrd.com/x/", **extra):
    return {"title": title, "category": category, "content": content, "source_file": url,
            "source_name": extra.pop("source_name", ""), "anchor_heading": extra.pop("anchor_heading", f"# {title}"),
            **extra}


class TestFacets:
    def test_feat_effect_is_benefit_not_stat_lines(self):
        rec = option_record("u::f", section("Expert Sniper", "Feats", FEAT,
                                            url="https://www.d20pfsrd.com/feats/combat-feats/expert-sniper-combat/",
                                            anchor_heading="# Expert Sniper (Combat)"))
        assert rec.kind == "feat" and rec.subkind == "combat" and rec.feat_types == ["combat"]
        assert rec.prerequisites == "Stealth 3 ranks."
        assert "reduce the penalty" in rec.effect and "Prerequisite" not in rec.effect
        assert "https://" not in rec.effect
        # the row leads with the Benefit, not the flavor line
        assert rec.summary == "You reduce the penalty on your Stealth checks to stay hidden while sniping by 10."

    def test_summary_keeps_a_second_sentence_after_a_short_lead(self):
        content = ("# Weapon Focus (Combat)\n\nChoose one type of weapon.\n\n**Prerequisites**: Proficiency with "
                   "selected weapon, base attack bonus +1.\n\n**Benefit**: Choose one type of weapon. You gain a +1 "
                   "bonus on all attack rolls you make using the selected weapon. That is all.\n")
        rec = option_record("u::wf", section("Weapon Focus", "Feats", content,
                                             url="https://www.d20pfsrd.com/feats/combat-feats/weapon-focus-combat/"))
        assert rec.summary == ("Choose one type of weapon. You gain a +1 bonus on all attack rolls you make using "
                               "the selected weapon.")

    def test_item_summary_skips_the_placement_restriction(self):
        content = ("# Advancing\n\n**Price** +2 bonus; **Aura** faint transmutation; **CL** 5th\n\nDESCRIPTION\n\n"
                   "This ability can only be placed on melee weapons. Once per round, when the wielder damages a "
                   "creature in melee with an advancing weapon, she can take a 5-foot step as a swift action.\n\n"
                   "CONSTRUCTION REQUIREMENTS\n\n**Feats** Craft Magic Arms and Armor\n")
        rec = option_record("u::adv", section("Advancing", "Weapon Special Abilities", content))
        assert rec.summary.startswith("Once per round, when the wielder damages")
        content = ("# Adaptive\n\n**Price** +1,000 gp\n\nDESCRIPTION\n\n**Requirement**: This ability can only be "
                   "placed on composite bows.\n\nAn adaptive bow responds to the strength of its wielder, acting as a "
                   "bow with a strength rating equal to its wielder's Strength bonus.\n\nCONSTRUCTION REQUIREMENTS\n")
        rec = option_record("u::ada", section("Adaptive", "Weapon Special Abilities", content))
        assert rec.summary.startswith("An adaptive bow responds")

    def test_trait_summary_is_the_benefit(self):
        content = ("# Accelerated Drinker\n\nYou know how to drink a potion efficiently.\n\n**Benefit**: You may drink "
                   "a potion as a move action instead of a standard action as long as you start your turn with the "
                   "potion in your hand.\n")
        rec = option_record("u::t", section("Accelerated Drinker", "Traits", content,
                                            url="https://www.d20pfsrd.com/traits/combat-traits/accelerated-drinker/"))
        assert rec.summary.startswith("You may drink a potion as a move action")

    def test_monster_feats_are_not_options(self):
        assert option_record("u::m", section("Awesome Blow", "Feats", FEAT,
                                             url="https://www.d20pfsrd.com/feats/monster-feats/awesome-blow/")) is None

    def test_spell_levels_split_slashed_classes(self):
        assert spell_levels(SPELL) == {"cleric": 2, "sorcerer": 3, "wizard": 3, "paladin": 2}
        rec = option_record("u::s", section("Abeyance", "Spells", SPELL))
        assert rec.classes == ["cleric", "paladin", "sorcerer", "wizard"]
        # cleric gets 2nd-level spells at 3, before the sorcerer (6) or paladin (7)
        assert rec.min_level == 3
        assert rec.subkind == "abjuration"
        assert rec.effect.startswith("Abeyance suppresses")

    def test_spell_unlock_levels_by_progression(self):
        assert spell_unlock_level("wizard", 3) == 5
        assert spell_unlock_level("sorcerer", 3) == 6
        assert spell_unlock_level("magus", 2) == 4
        assert spell_unlock_level("paladin", 1) == 4
        assert spell_unlock_level("adept", 1) is None

    def test_item_price_slot_and_description(self):
        assert parse_price_gp(ITEM) == 600
        assert item_slot(ITEM) == "none"
        assert effect_text("Wondrous Items", "Abjurant Salt", ITEM).startswith("Carried in a tube")
        assert "Craft Wondrous" not in effect_text("Wondrous Items", "Abjurant Salt", ITEM)

    def test_prerequisite_numbers(self):
        p = parse_prerequisites("Dex 15, Point-Blank Shot, base attack bonus +6, character level 5th, rogue level 4th")
        assert p["min_bab"] == 6 and p["min_char_level"] == 5 and p["class_levels"] == {"rogue": 4}
        assert parse_prerequisites("Stealth 3 ranks") == {}

    def test_archetype_class_from_url(self):
        assert archetype_class("https://www.d20pfsrd.com/classes/hybrid-classes/slayer/archetypes/x/sniper/") == "slayer"
        assert archetype_class("https://www.d20pfsrd.com/classes/unchained-classes/monk-unchained/archetypes/x/") == "unchained monk"

    def test_racial_trait_race_singular(self):
        assert racial_trait_race("Creepy Doll (Halflings Alternate Racial Trait)", "Race: Halflings") == "halfling"
        assert racial_trait_race("Dragon Slayer (2 RP) (Half-orcs Alternate Racial Trait)", "Race: Half-orcs") == "half-orc"

    def test_class_feature_title_markup_cleaned(self):
        rec = option_record("u::c", section("Swift Tracker ([Ex](https://x/y)) (Ranger)", "Classes",
                                            "At 8th level, a ranger can move at normal speed while tracking.",
                                            source_name="Class: Ranger"))
        assert rec.title == "Swift Tracker (Ex) (Ranger)"
        assert rec.classes == ["ranger"] and rec.min_level == 8 and rec.class_levels == {"ranger": 8}

    def test_class_tables_are_skipped(self):
        assert option_record("u::t", section("Table: Assassin (Assassin)", "Classes", "| x |",
                                             source_name="Prestige Class: Assassin")) is None

    def test_trait_type_and_race_from_url_and_h1(self):
        rec = option_record("u::t", section("Sprint", "Traits", "Fast.\n\n**Benefit**: +10 ft. speed when charging.",
                                            url="https://www.d20pfsrd.com/traits/race-traits/sprint-gnome/",
                                            anchor_heading="# Sprint (Gnome)"))
        assert rec.kind == "trait" and rec.subkind == "race" and rec.race == "gnome"
        drawback = option_record("u::d", section("Anxious", "Traits", "x\n\n**Drawback**: -2 on saves.",
                                                 url="https://www.d20pfsrd.com/traits/drawbacks/anxious/"))
        assert drawback.subkind == "drawback"


def rec(uid, title, kind="feat", prereq=None, **kw):
    return {"id": uid, "title": title, "kind": kind, "prerequisites": prereq, **kw}


class TestFeatGraph:
    def test_requires_and_required_by(self):
        records = {
            "pbs": rec("pbs", "Point-Blank Shot", prereq=None),
            "ps": rec("ps", "Precise Shot", prereq="Point-Blank Shot."),
            "ips": rec("ips", "Improved Precise Shot", prereq="Dex 19, Point-Blank Shot, Precise Shot, base attack bonus +11."),
            "wf": rec("wf", "Weapon Focus", prereq="Proficiency with selected weapon, base attack bonus +1."),
            "x": rec("x", "Lunge", prereq="Weapon Focus (longspear) or Weapon Focus (glaive)"),
        }
        build_feat_graph(records)
        assert records["ips"]["requires"] == ["pbs", "ps"]
        assert sorted(records["pbs"]["required_by"]) == ["ips", "ps"]
        # a parenthetical weapon choice still resolves, once
        assert records["x"]["requires"] == ["wf"]
        assert "requires" not in records["pbs"]

    def test_counts_as_from_effect_text(self):
        records = {
            "ce": rec("ce", "Combat Expertise", prereq="Int 13."),
            "df": rec("df", "Dirty Fighting", effect="This feat counts as having Dex 13, Int 13, Combat Expertise, "
                                                    "and Improved Unarmed Strike for the purposes of meeting the prerequisites"),
        }
        build_feat_graph(records)
        assert records["df"]["counts_as"] == ["ce"]


class TestWhereClause:
    def test_no_filters(self):
        assert where_clause() is None

    def test_kind_only(self):
        assert where_clause(kind="feat") == {"kind": "feat"}
        assert where_clause(kind=["feat", "trait"]) == {"kind": {"$in": ["feat", "trait"]}}

    def test_class_filter_keeps_options_open_to_all(self):
        w = where_clause(classes=["slayer"])
        assert w == {"$or": [{"class_bound": False}, {"c_slayer": True}]}

    def test_rogue_includes_unchained_rogue(self):
        assert class_variants("rogue") == ["rogue", "unchained rogue"]
        w = where_clause(classes=["rogue"], max_level=5)
        ors = w["$or"]
        assert {"$and": [{"c_unchained_rogue": True}, {"cl_unchained_rogue": {"$lte": 5}}]} in ors
        assert {"$and": [{"class_bound": False}, {"min_level": {"$lte": 5}}]} in ors

    def test_combined_filters_are_anded(self):
        w = where_clause(kind="feat", max_level=3, race="Halfling", max_price_gp=1000)
        assert w["$and"] == [{"kind": "feat"}, {"race": {"$in": ["", "halfling"]}},
                             {"min_level": {"$lte": 3}}, {"price_gp": {"$lte": 1000}}]


class TestMetadataAndRows:
    def test_metadata_flattens_classes_and_unknowns(self):
        m = metadata_for(rec("s", "Haste", kind="spell", classes=["wizard", "unchained summoner"],
                             class_levels={"wizard": 3}, min_level=5, feat_types=[]))
        assert m["c_wizard"] is True and m["cl_wizard"] == 3
        # level unknown for this class: 0 passes every level filter
        assert m["cl_unchained_summoner"] == 0
        assert m["class_bound"] is True and m["race"] == "" and m["price_gp"] == -1

    def test_row_shows_spell_levels_and_prereqs(self):
        row = format_row(rec("s", "Haste", kind="spell", subkind="transmutation",
                             class_levels={"wizard": 3, "bard": 3}, summary="Faster."), 2)
        assert row.startswith("2. Haste [spell/transmutation] (bard 3, wizard 3)")
        assert "Faster." in row

    def test_normalize_name(self):
        assert normalize_name("Sniper’s Eye (Ex)") == "sniper's eye"
        assert normalize_name("Point-Blank Shot") == "point blank shot"


class FakeEmbedder:
    def __init__(self, name="model-a"):
        self.name = name

    def documents(self, texts):
        return [[1.0, 0.0] for _ in texts]


class TestRebuildRecords:
    SECTIONS = {"u::f": section("Expert Sniper", "Feats", FEAT), "u::s": section("Abeyance", "Spells", SPELL)}

    @pytest.fixture
    def built(self, tmp_path):
        index = OptionsIndex(persist_dir=tmp_path, embedder=FakeEmbedder())
        index.build(self.SECTIONS, verbose=False)
        return index

    def test_rewrites_records_when_the_options_match(self, built):
        changed = {**self.SECTIONS, "u::f": section("Expert Sniper", "Feats", FEAT.replace("by 10", "by 15"))}
        assert built.rebuild_records(changed) == {"options": 2}
        stored = json.loads(built.records_path.read_text(encoding="utf-8"))
        assert stored["records"]["u::f"]["summary"].endswith("by 15.")

    def test_refuses_another_embedder(self, built, tmp_path):
        before = built.records_path.read_bytes()
        with pytest.raises(RuntimeError, match="built with model-a, not model-b"):
            OptionsIndex(persist_dir=tmp_path, embedder=FakeEmbedder("model-b")).rebuild_records(self.SECTIONS)
        assert built.records_path.read_bytes() == before

    def test_refuses_added_or_removed_options(self, built):
        before = built.records_path.read_bytes()
        with pytest.raises(RuntimeError, match="1 not embedded, 1 gone"):
            built.rebuild_records({"u::f": self.SECTIONS["u::f"], "u::new": self.SECTIONS["u::s"]})
        assert built.records_path.read_bytes() == before

    def test_refuses_without_a_collection(self, tmp_path):
        with pytest.raises(RuntimeError, match="no options collection"):
            OptionsIndex(persist_dir=tmp_path, embedder=FakeEmbedder()).rebuild_records(self.SECTIONS)
