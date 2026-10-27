"""Tests for config entry resolution and template-mode title options.

Covers the ``depth`` entry option, ``template_options()``, and the title
shaping that ``process_markdown_template`` does for option pages whose H1 is
a bare word ("Battle", "Cloud") or carries a qualifier ("Juju (PZO9436)").
"""

from pfruleslawyer.preprocessing.from_db import (
    resolve_urls_for_entry,
    template_options,
    unmatched_entry_urls,
    url_depth_below,
)
from pfruleslawyer.preprocessing.processor import (
    flip_comma_name,
    apply_title_suffix,
    process_markdown_template,
    strip_ability_type_suffix,
    strip_markdown_footnote,
    strip_trailing_parenthetical,
)

DOMAINS = "https://www.d20pfsrd.com/classes/core-classes/cleric/domains/paizo-domains/"
URLS = [
    DOMAINS,
    DOMAINS + "air-domain/",
    DOMAINS + "air-domain/cloud/",
    DOMAINS + "air-domain/lightning-subdomain/",
    DOMAINS + "animal-domain/",
    "https://www.d20pfsrd.com/classes/core-classes/cleric/domains/gods-pantheons/",
]


class TestDepth:
    def test_depth_counts_segments_below_pattern_base(self):
        pattern = DOMAINS + "*"
        assert url_depth_below(DOMAINS, pattern) == 0
        assert url_depth_below(DOMAINS + "air-domain/", pattern) == 1
        assert url_depth_below(DOMAINS + "air-domain", pattern) == 1
        assert url_depth_below(DOMAINS + "air-domain/cloud/", pattern) == 2

    def test_url_outside_base_is_negative(self):
        assert url_depth_below("https://www.d20pfsrd.com/feats/", DOMAINS + "*") == -1

    def test_entry_depth_one_takes_domains_only(self):
        entry = {"pattern": DOMAINS + "*", "depth": 1}
        urls = [u for u, _, _ in resolve_urls_for_entry(entry, URLS)]
        assert urls == [DOMAINS + "air-domain/", DOMAINS + "animal-domain/"]

    def test_entry_depth_two_takes_subdomains_only(self):
        entry = {"pattern": DOMAINS + "*", "depth": 2}
        urls = [u for u, _, _ in resolve_urls_for_entry(entry, URLS)]
        assert urls == [DOMAINS + "air-domain/cloud/", DOMAINS + "air-domain/lightning-subdomain/"]

    def test_without_depth_a_glob_matches_every_level(self):
        entry = {"pattern": DOMAINS + "*", "exclude_index_pages": True}
        urls = [u for u, _, _ in resolve_urls_for_entry(entry, URLS)]
        assert len(urls) == 4
        assert DOMAINS not in urls


class TestTemplateOptions:
    def test_only_template_keys_are_picked_up(self):
        entry = {
            "pattern": "x/*", "mode": "template", "category": "Oracle Mysteries",
            "title_suffix": "Mystery", "alias_templates": ["{name} Oracle"],
            "strip_parenthetical": True, "strip_prefixes": ["Simple Template: "], "depth": 1,
        }
        assert template_options(entry) == {
            "title_suffix": "Mystery",
            "alias_templates": ["{name} Oracle"],
            "strip_parenthetical": True,
            "strip_prefixes": ["Simple Template: "],
        }

    def test_entry_without_options_gives_empty_dict(self):
        assert template_options({"pattern": "x/*", "mode": "template"}) == {}


class TestTitleHelpers:
    def test_ability_type_with_qualifier_is_stripped(self):
        assert strip_ability_type_suffix("Eternal Opposition (Ex; Samsaran)") == "Eternal Opposition"
        assert strip_ability_type_suffix("Mind Trick (Su, Sp)") == "Mind Trick"
        assert strip_ability_type_suffix("Fast Study") == "Fast Study"

    def test_trailing_parenthetical(self):
        assert strip_trailing_parenthetical("Ancients’ Flight (Oratory)") == "Ancients’ Flight"
        assert strip_trailing_parenthetical("Juju (PAP39/PZO9039)") == "Juju"
        assert strip_trailing_parenthetical("Order of the Beast (ACG)") == "Order of the Beast"
        assert strip_trailing_parenthetical("Ronin/Knight Errant") == "Ronin/Knight Errant"

    def test_markdown_footnote(self):
        assert strip_markdown_footnote("Bleeding Attack\\*") == "Bleeding Attack"
        assert strip_markdown_footnote("Bleeding Attack*") == "Bleeding Attack"
        assert strip_markdown_footnote("Bleeding Attack") == "Bleeding Attack"
        assert strip_markdown_footnote("Bleeding Attack\\* (Ex)") == "Bleeding Attack (Ex)"

    def test_title_suffix_is_added_once(self):
        assert apply_title_suffix("Battle", "Mystery") == "Battle Mystery"
        assert apply_title_suffix("Doubt Oracle Curse", "Curse") == "Doubt Oracle Curse"
        assert apply_title_suffix("Air Domain", "Domain") == "Air Domain"
        assert apply_title_suffix("Cloud", None) == "Cloud"


class TestTemplateManifest:
    def test_bare_name_gets_suffix_and_aliases(self):
        manifest = process_markdown_template(
            "# Battle\n\nSpirit magic spells...", "https://x/oracle/mysteries/paizo-oracle-mysteries/battle/",
            "Oracle Mysteries", title_suffix="Mystery", alias_templates=["{name} Oracle"],
        )
        section = manifest["sections"][0]
        assert section["title"] == "Battle Mystery"
        assert section["aliases"] == ["Battle Oracle"]
        assert section["anchor_heading"] == "# Battle"
        assert section["index_anchor"] is False
        assert "Battle Mystery" in section["description"]

    def test_parenthetical_is_dropped_before_suffix(self):
        manifest = process_markdown_template(
            "# Juju (PZO9436)\n\n...", "https://x/juju-faiths-philosophies/",
            "Oracle Mysteries", title_suffix="Mystery", strip_parenthetical=True,
        )
        assert manifest["sections"][0]["title"] == "Juju Mystery"

    def test_ability_tag_with_qualifier_and_footnote(self):
        manifest = process_markdown_template(
            "# Bleeding Attack\\* (Ex)\n\n...", "https://x/bleeding-attack/", "Rogue Talents",
        )
        assert manifest["sections"][0]["title"] == "Bleeding Attack"
        assert "aliases" not in manifest["sections"][0]

    def test_footnote_inside_ability_tag(self):
        manifest = process_markdown_template(
            "# Crippling Strike (Ex\\*)\n\n...", "https://x/crippling-strike-ex/", "Rogue Talents",
        )
        assert manifest["sections"][0]["title"] == "Crippling Strike"

    def test_alias_equal_to_title_is_not_repeated(self):
        manifest = process_markdown_template(
            "# Air\n\n...", "https://x/air/", "Arcane Schools",
            title_suffix="Elemental School", alias_templates=["{name} School", "{name} Elemental School"],
        )
        section = manifest["sections"][0]
        assert section["title"] == "Air Elemental School"
        assert section["aliases"] == ["Air School"]

    def test_prefix_is_stripped_before_the_suffix(self):
        # Bestiary simple templates: "Simple Template: Advanced (CR +1)" -> "Advanced Template"
        m = process_markdown_template(
            "# Simple Template: Advanced (CR +1)\n\nCreatures with the advanced template...",
            "https://example.com/templates/advanced-creature-cr-1/", "Templates",
            title_suffix="Template", strip_parenthetical=True,
            strip_prefixes=["Simple Template: ", "Simple Corruption Template: "],
        )
        section = m["sections"][0]
        assert section["title"] == "Advanced Template"
        assert section["anchor_heading"] == "# Simple Template: Advanced (CR +1)"
        assert section["index_anchor"] is False
        assert "Advanced Template" in section["description"]
        # a name that already ends with the suffix, and one with no prefix, are left alone
        assert process_markdown_template("# Fungoid Simple Template (CR+1)\n", "x/fungoid/", "Templates",
                                         title_suffix="Template", strip_parenthetical=True,
                                         strip_prefixes=["Simple Template: "])["sections"][0]["title"] == "Fungoid Simple Template"
        assert process_markdown_template("# Vampire (CR +2)\n", "x/vampire/", "Templates",
                                         title_suffix="Template", strip_parenthetical=True,
                                         strip_prefixes=["Simple Template: "])["sections"][0]["title"] == "Vampire Template"

    def test_comma_inverted_name_is_flipped(self):
        m = process_markdown_template("# Zombie, Juju (CR +1)\n", "x/zombie-juju/", "Templates",
                                      title_suffix="Template", strip_parenthetical=True, flip_comma=True)
        assert m["sections"][0]["title"] == "Juju Zombie Template"
        assert m["sections"][0]["anchor_heading"] == "# Zombie, Juju (CR +1)"
        # no comma, or an unflippable one, is left alone
        assert flip_comma_name("Vampire") == "Vampire"
        assert flip_comma_name("A, B, C") == "A, B, C"

    def test_alias_that_extends_the_title_is_dropped(self):
        manifest = process_markdown_template(
            "# Doubt Oracle Curse\n\n...", "https://x/doubt-oracle-curse/", "Oracle Curses",
            title_suffix="Curse", alias_templates=["{name} Oracle Curse"],
        )
        section = manifest["sections"][0]
        assert section["title"] == "Doubt Oracle Curse"
        assert "aliases" not in section

    def test_default_behaviour_unchanged(self):
        manifest = process_markdown_template("# Fireball\n\n...", "https://x/fireball/", "Spells")
        section = manifest["sections"][0]
        assert section["title"] == "Fireball"
        assert "aliases" not in section
        assert "index_anchor" not in section


class TestUnmatchedEntryUrls:
    def test_case_and_trailing_slash_differences_are_reported(self):
        config = {"entries": [
            {"url": "https://www.d20pfsrd.com/classes/core-classes/bard/", "mode": "class"},
            {"urls": [
                "https://www.d20pfsrd.com/CLASSES/ALTERNATE-CLASSES/ninja/",
                "https://www.d20pfsrd.com/classes/unchained-classes/barbarian-unchained",
                "https://www.d20pfsrd.com/classes/alternate-classes/samurai/",
            ], "mode": "class"},
            {"pattern": "https://www.d20pfsrd.com/feats/*", "mode": "template"},
        ]}
        cached = [
            "https://www.d20pfsrd.com/classes/core-classes/bard/",
            "https://www.d20pfsrd.com/classes/alternate-classes/ninja/",
            "https://www.d20pfsrd.com/classes/unchained-classes/barbarian-unchained/",
            "https://www.d20pfsrd.com/classes/alternate-classes/samurai/",
        ]
        assert unmatched_entry_urls(config, cached) == [
            "https://www.d20pfsrd.com/CLASSES/ALTERNATE-CLASSES/ninja/",
            "https://www.d20pfsrd.com/classes/unchained-classes/barbarian-unchained",
        ]

    def test_all_matched_is_empty(self):
        config = {"entries": [{"url": "https://x/a/", "mode": "full"}]}
        assert unmatched_entry_urls(config, ["https://x/a/"]) == []


class TestDragonKindTitles:
    """The page above a dragon's age-category statblocks is named by the kind."""

    def test_family_tag_is_dropped_and_dragon_appended(self):
        m = process_markdown_template(
            "# (Chromatic) Green\n\nContents...", "x/dragons/dragon/chromatic-green/", "Dragons",
            strip_prefixes=["(Chromatic)", "(Metallic)", "(Imperial)", "(Primal)"], title_suffix="Dragon",
        )
        section = m["sections"][0]
        assert section["title"] == "Green Dragon"
        assert section["anchor_heading"] == "# (Chromatic) Green"
        # "Green" alone must not be a title key
        assert section["index_anchor"] is False
        assert section["description"].startswith("The Green Dragon as a kind")
        assert process_markdown_template("# (Imperial) Sky\n", "x/imperial-sky/", "Dragons",
                                         strip_prefixes=["(Imperial)"], title_suffix="Dragon")["sections"][0]["title"] == "Sky Dragon"


class TestNamedItemTitles:
    """Named magic items are indexed by the name a question would use."""

    def test_comma_inverted_item_name_is_flipped_and_tag_dropped(self):
        m = process_markdown_template(
            "# Ring of Spell Storing, Minor\n\n**Aura** moderate...", "x/rings/ring-of-spell-storing-minor/",
            "Rings", strip_parenthetical=True, flip_comma=True,
        )
        section = m["sections"][0]
        assert section["title"] == "Minor Ring of Spell Storing"
        assert section["anchor_heading"] == "# Ring of Spell Storing, Minor"
        assert "index_anchor" not in section
        m = process_markdown_template(
            "# Mammoth Hide (MTT)\n", "x/specific-magic-armor/mammoth-hide-mtt/",
            "Specific Magic Armor", strip_parenthetical=True, flip_comma=True,
        )
        assert m["sections"][0]["title"] == "Mammoth Hide"
        assert m["sections"][0]["description"].startswith("The specific magic armor or shield Mammoth Hide")

    def test_variants_collapse_to_the_bare_name_but_keep_the_full_h1(self):
        # Twelve "Ring of Summoning Affinity (X)" pages all answer to the bare name;
        # the H1 stays the anchor (indexed as a second title key) so "(Aeon)" still picks one.
        m = process_markdown_template(
            "# Ring of Summoning Affinity (Aeon)\n", "x/rings/ring-of-summoning-affinity-aeon/",
            "Rings", strip_parenthetical=True, flip_comma=True,
        )
        section = m["sections"][0]
        assert section["title"] == "Ring of Summoning Affinity"
        assert section["anchor_heading"] == "# Ring of Summoning Affinity (Aeon)"
        assert section.get("index_anchor", True) is True

    def test_metamagic_rod_is_named_by_its_feat_with_aliases(self):
        m = process_markdown_template(
            "# Metamagic Rod, Empower\n\n**Aura** strong...", "x/rods/metamagic-rods/metamagic-empower/",
            "Rods", strip_prefixes=["Metamagic Rod,"], title_suffix="Metamagic Rod",
            alias_templates=["{name} Rod", "Rod of {name}"],
        )
        section = m["sections"][0]
        assert section["title"] == "Empower Metamagic Rod"
        assert section["aliases"] == ["Empower Rod", "Rod of Empower"]
        # the bare feat name "Empower" must not become a title key
        assert section["index_anchor"] is False
        assert section["anchor_heading"] == "# Metamagic Rod, Empower"


class TestConfigConsistency:
    """Every category the real config indexes title-only has its weights and description template."""

    def test_template_categories_have_weights_and_descriptions(self):
        import yaml
        from pathlib import Path
        from pfruleslawyer.preprocessing.processor import CATEGORY_DESCRIPTION_TEMPLATES

        config = yaml.safe_load(Path("config/preprocess_config.yaml").read_text(encoding="utf-8"))
        weights = config["category_weights"]
        template_categories = {e["category"] for e in config["entries"] if e.get("mode") == "template"}
        # A template-mode category without weights is embedded with the defaults; only the
        # bestiary templates and the dragon kinds want that (their body answers the
        # question), so anything else is a slip
        missing_weights = sorted(c for c in template_categories if c not in weights)
        assert missing_weights == ["Dragons", "Templates"], f"template categories without category_weights: {missing_weights}"
        # Title-only categories carry no keyword/semantic weight: nothing but the name finds them
        title_only = {c for c, w in weights.items() if isinstance(w, dict) and w.get("semantic_weight") == 0}
        for category in ("Specific Magic Weapons", "Specific Magic Armor", "Rings", "Rods", "Staves",
                         "Wondrous Items", "Spells"):
            assert category in title_only, category
            assert weights[category]["keyword_boost"] == 0
            assert weights[category]["subheading_boost"] == 0
        missing_descriptions = sorted(c for c in template_categories if c not in CATEGORY_DESCRIPTION_TEMPLATES)
        # Older option categories fall back to the generic template; the item categories must not
        assert not (set(missing_descriptions) & {
            "Specific Magic Weapons", "Specific Magic Armor", "Rings", "Rods", "Staves"}), missing_descriptions
        # Artifacts, relics and legacy items are deliberately not indexed (adventure spoilers)
        assert not ({"Artifacts", "Relics", "Legacy Items"} & template_categories)
