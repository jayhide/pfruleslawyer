"""Unit tests for the H3 heading sections of class pages and FAQ keywords."""

from pfruleslawyer.preprocessing.processor import (
    extract_class_heading_sections, extract_class_overview, extract_faq_keywords, faq_topic,
    process_markdown_faq,
)

PRESTIGE_PAGE = """# Mystic Theurge

Flavor text about the mystic theurge, who studies both arcane and divine magic.

### Requirements {#requirements}

To qualify to become a mystic theurge, a character must fulfill all the following criteria.

**Skills**: Knowledge (arcana) 3 ranks, Knowledge (religion) 3 ranks.

**Spells**: Able to cast 2nd-level divine spells and 2nd-level arcane spells.

### Class Skills {#class_skills}

The mystic theurge's class skills are Knowledge (arcana), Knowledge (religion), Sense Motive, and Spellcraft.

**Skill Ranks at Each Level**: 2 + Int modifier.

### Class Features {#class_features}

All of the following are class features of the mystic theurge.

#### Weapon and Armor Proficiency {#weapon_and_armor_proficiency}

Mystic theurges gain no proficiency with any weapon or armor.

#### Combined Spells (Su) {#combined_spells_su}

A mystic theurge can prepare and cast spells from one of his spellcasting classes using the available slots from any of his other spellcasting classes.

### Alternate Requirements: {#alternate_requirements}

Some campaigns allow a mystic theurge to qualify with 1st-level spells of each kind instead of 2nd-level spells.
"""


class TestClassHeadingSections:
    def test_requirements_and_class_skills_extracted(self):
        sections = extract_class_heading_sections(PRESTIGE_PAGE, "Mystic Theurge")
        by_id = {s["id"]: s for s in sections}
        req = by_id["mystic_theurge_requirements"]
        assert req["title"] == "Requirements (Mystic Theurge)"
        assert req["anchor_heading"] == "### Requirements {#requirements}"
        assert req["end_at_heading"] == "### Class Skills {#class_skills}"
        assert "2nd-level divine spells" in req["content"]
        assert req["index_anchor"] is False
        assert "mystic theurge" in req["keywords"]
        assert "mystic theurge" in req["description"].lower()
        assert by_id["mystic_theurge_class_skills"]["end_at_heading"] == "### Class Features {#class_features}"

    def test_short_lead_in_skipped_and_h4s_not_taken(self):
        ids = [s["id"] for s in extract_class_heading_sections(PRESTIGE_PAGE, "Mystic Theurge")]
        assert "mystic_theurge_class_features" not in ids  # one sentence before the first H4
        assert "mystic_theurge_combined_spells_su" not in ids  # H4s belong to the feature extractor

    def test_block_bounded_by_next_heading_of_any_level(self):
        page = PRESTIGE_PAGE.replace(
            "All of the following are class features of the mystic theurge.",
            "All of the following are class features of the mystic theurge. " * 3,
        )
        sections = {s["id"]: s for s in extract_class_heading_sections(page, "Mystic Theurge")}
        assert sections["mystic_theurge_class_features"]["end_at_heading"] == (
            "#### Weapon and Armor Proficiency {#weapon_and_armor_proficiency}"
        )

    def test_specific_heading_keeps_anchor_and_drops_colon(self):
        sections = {s["id"]: s for s in extract_class_heading_sections(PRESTIGE_PAGE, "Mystic Theurge")}
        alt = sections["mystic_theurge_alternate_requirements"]
        assert alt["title"] == "Alternate Requirements (Mystic Theurge)"
        assert alt["index_anchor"] is True
        assert alt["end_at_heading"] is None

    def test_overview_unchanged(self):
        overview = extract_class_overview(PRESTIGE_PAGE, "Mystic Theurge")
        assert overview["end_at_heading"] == "### Requirements {#requirements}"
        assert "Flavor text" in overview["content"]


class TestFaqKeywords:
    def test_topic_label(self):
        assert faq_topic("Item Creation Feats: Does a caster level from a spell-like ability count?") == "Item Creation Feats"
        assert faq_topic("What makes something a fear effect? What about a morale effect?") is None
        assert faq_topic("Is it true: yes or no?") is None  # question before the colon

    def test_topic_and_parts_then_noun_phrases(self):
        keywords = extract_faq_keywords(
            "Size increases and effective size increases: How does damage work if I have "
            "various effects that change my actual size, my effective size, and my damage dice?"
        )
        assert keywords[:3] == ["size increases and effective size increases", "size increases", "effective size increases"]
        assert "actual size" in keywords and "damage dice" in keywords
        assert "i" not in keywords and "effects" not in keywords

    def test_comma_and_list_topic_split(self):
        keywords = extract_faq_keywords("Spell-Like Abilities, Casting, and Prerequisites: Does a creature count?")
        assert "spell-like abilities" in keywords and "casting" in keywords and "prerequisites" in keywords
        assert "and prerequisites" not in keywords

    def test_generic_single_words_dropped(self):
        keywords = extract_faq_keywords("What makes something a fear effect? What about a morale effect?")
        assert keywords == ["morale effect"]


class TestFaqDescription:
    def test_short_answer_gets_the_question(self):
        manifest = process_markdown_faq(
            "## Sleep: What penalties happen if a character stays up all night?\n\nThe character is fatigued.\n",
            "https://paizo.com/paizo/faq/x",
        )
        section = manifest["sections"][0]
        assert section["description"] == (
            "The character is fatigued. (Sleep: What penalties happen if a character stays up all night?)"
        )
        assert section["keywords"][0] == "sleep"

    def test_long_answer_is_the_description(self):
        answer = "Generally yes. " + "More detail about the ruling follows here. " * 5
        manifest = process_markdown_faq(f"## Does it work?\n\n{answer}\n", "https://paizo.com/paizo/faq/x")
        description = manifest["sections"][0]["description"]
        assert description.startswith("Generally yes.") and len(description) <= 150
