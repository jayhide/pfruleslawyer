"""Unit tests for following links in rules text (`RulesVectorStore.resolve_link`)."""

from unittest.mock import patch

import pytest

from pfruleslawyer.rag.rules_lawyer import SourceRegistry, format_followed_section, format_link_error
from pfruleslawyer.search.vector_store import MAX_LISTED_SECTIONS, RulesVectorStore, anchor_key

SITE = "https://www.d20pfsrd.com"
ABILITIES = f"{SITE}/basics-ability-scores/ability-scores/"
ROGUE = f"{SITE}/classes/unchained-classes/rogue-unchained/"
KINETICIST = f"{SITE}/alternative-rule-systems/paizo-rules-systems/occult-adventures/occult-classes/kineticist/"
UMR = f"{SITE}/bestiary/rules-for-monsters/universal-monster-rules/"
POWER = f"{SITE}/feats/combat-feats/power-attack-combat/"

# page -> [(section id, title, heading text, anchor id or None)]
PAGES = {
    ABILITIES: [
        ("overview", "Ability Scores", "Ability Scores", None),
        ("bonus_types", "Bonus", "Bonus", "bonus"),
        ("dex", "Dexterity", "Dexterity (Dex)", "dexterity_dex"),
        ("bab", "Base Attack Bonus", "Base Attack Bonus (BAB)", "base_attack_bonus_bab"),
        ("plane", "Material Plane", "Material Plane", "material_plane"),
    ],
    ROGUE: [
        ("overview", "Unchained Rogue (Class Overview)", "Unchained Rogue", None),
        ("sneak", "Sneak Attack (Unchained Rogue)", "Sneak Attack", "sneak_attack"),
    ],
    KINETICIST: [("overview", "Kineticist", "Kineticist", None)],
    UMR: [("dr", "Damage Reduction", "Damage Reduction (Ex or Su)", "damage_reduction_ex_or_su")],
    POWER: [("power_attack", "Power Attack", "Power Attack", None)],
}


@pytest.fixture
def store():
    with patch.object(RulesVectorStore, "__init__", lambda self, **kwargs: None):
        s = RulesVectorStore()
    s._keyword_index = {}
    s._url_index, s._anchor_id_index, s._heading_to_section = {}, {}, {}
    s._section_metadata, records = {}, {}
    for page, sections in PAGES.items():
        s._url_index[page] = [f"{page}::{sid}" for sid, *_ in sections]
        s._anchor_id_index[page] = {a: f"{page}::{sid}" for sid, _, _, a in sections if a}
        s._heading_to_section[page] = {h.lower(): f"{page}::{sid}" for sid, _, h, a in sections if a}
        for sid, title, heading, anchor in sections:
            line = f"## {heading} {{#{anchor}}}" if anchor else f"# {heading}"
            s._section_metadata[f"{page}::{sid}"] = {
                "title": title, "description": "", "source_name": "Page", "anchor_heading": line}
            records[f"{page}::{sid}"] = {"content": f"{line}\n\nText of {title}."}
    s._load_sections = lambda: records
    return s


@pytest.mark.parametrize("a, b", [
    ("TOC-Dexterity-Dex-", "dexterity_dex"),
    ("Dexterity (Dex)", "dexterity_dex"),
    ("35TOC-Armor-Class-AC-", "armor_class_ac"),
    ("notes-2", "notes_2"),
])
def test_anchor_key_ignores_spelling(a, b):
    assert anchor_key(a) == anchor_key(b)


@pytest.mark.parametrize("url, expected", [
    (f"{ABILITIES}#dexterity_dex", f"{ABILITIES}::dex"),
    (f"{ABILITIES.rstrip('/')}#TOC-Dexterity-Dex-", f"{ABILITIES}::dex"),
    # "bonus" is a substring of this fragment; the exact heading must win
    (f"{ABILITIES}#TOC-Base-Attack-Bonus-BAB-", f"{ABILITIES}::bab"),
    (f"{ABILITIES}#TOC-Material-Plane1", f"{ABILITIES}::plane"),
    (f"{ABILITIES}ability-scores#TOC-Dexterity-Dex-", f"{ABILITIES}::dex"),
    (f"{SITE}/alternative-rule-systems/occult-adventures/occult-classes/kineticist", f"{KINETICIST}::overview"),
    (f"{SITE}/bestiary/rules-for-monsters/creature-types/universal-monster-rules#TOC-Damage-Reduction-Ex-or-Su-",
     f"{UMR}::dr"),
])
def test_link_resolves(store, url, expected):
    result = store.resolve_link(url)
    assert result.get("id") == expected
    assert "note" not in result


def test_core_class_link_uses_the_unchained_page_and_says_so(store):
    result = store.resolve_link(f"{SITE}/classes/core-classes/rogue#TOC-Sneak-Attack")
    assert result["id"] == f"{ROGUE}::sneak"
    registry = SourceRegistry()
    text = format_followed_section(result, registry)
    assert "unchained version" in text
    # the note is not rules text, so cite mode must not be able to quote it
    assert "unchained version" not in registry.content(1)


def test_unknown_core_class_feature_lists_the_unchained_sections(store):
    result = store.resolve_link(f"{SITE}/classes/core-classes/rogue#TOC-Trap-Sense-Ex-")
    assert result["error"] == "Fragment not found"
    text = format_link_error(result)
    assert "unchained version" in text
    assert f"- Sneak Attack (Unchained Rogue) ({ROGUE}#sneak_attack)" in text


def test_link_without_fragment_names_the_other_sections(store):
    result = store.resolve_link(ABILITIES)
    assert result["id"] == f"{ABILITIES}::overview"
    assert f"Dexterity ({ABILITIES}#dexterity_dex)" in result["other_sections"]
    assert f"- Dexterity ({ABILITIES}#dexterity_dex)" in format_followed_section(result)


def test_single_section_page_lists_nothing(store):
    result = store.resolve_link(POWER)
    assert "other_sections" not in result
    assert "several sections" not in format_followed_section(result)


def test_section_list_is_capped(store):
    uid = f"{ABILITIES}::dex"
    listed = store._list_sections(ABILITIES, [uid] * (MAX_LISTED_SECTIONS + 5))
    assert len(listed) == MAX_LISTED_SECTIONS + 1
    assert listed[-1] == "... and 5 more"


def test_page_not_indexed(store):
    url = f"{SITE}/gamemastering/afflictions/poison"
    assert store.resolve_link(url) == {"error": "URL not in database", "url": url}
    assert format_link_error(store.resolve_link(url)) == "Error: URL not in database"
