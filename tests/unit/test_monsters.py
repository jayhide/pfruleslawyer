"""Unit tests for monster statblock processing and the bestiary content filters."""

import pytest

from pfruleslawyer.preprocessing.filters import copyright_text, is_third_party_html
from pfruleslawyer.preprocessing.from_db import (
    matches_relative_exclude,
    passes_content_filters,
)
from pfruleslawyer.preprocessing.monsters import (
    flip_comma_name,
    has_statblock,
    is_alternate_name,
    monster_title_and_aliases,
    parse_statblock_header,
    process_markdown_monster,
    split_parenthetical,
)

# Stand-in for Lemmatizer.is_known_word: English words spaCy knows
COMMON = {"giant", "envy", "human", "small", "queen", "abyss", "common", "killer", "whale", "nemesis", "devil"}


def is_common(word: str) -> bool:
    return word.lower() in COMMON

WOLF = """# Wolf

Wolf CR 1

This powerful canine watches its prey with piercing yellow eyes.

**XP 400**
N Medium [animal](https://www.d20pfsrd.com/bestiary/rules-for-monsters/creature-types#TOC-Animal)
**Init** +2; **Senses** [low-light vision](https://example.com), [scent](https://example.com)

DEFENSE

**AC** 14, touch 12, flat-footed 12

OFFENSE

**Speed** 50 ft.

STATISTICS

**Str** 13, **Dex** 15

**Subpages**

* [Wolf, Dire](https://www.d20pfsrd.com/bestiary/monster-listings/animals/canines/wolf/dire-wolf/)
"""

NALFESHNEE = """# Demon, Nalfeshnee

Nalfeshnee CR 14

A towering, corpulent beast.

**XP 38,400**
CE Huge [outsider](https://example.com) ([chaotic](https://example.com), [demon](https://example.com), [evil](https://example.com), [extraplanar](https://example.com))
**Init** +5;

DEFENSE
OFFENSE
STATISTICS
"""

SPLIT_LINES = """# Scorpion, Black

This towering scorpion's carapace is as black as coal.

Black Scorpion
 CR 15
**XP 51,200**
N Colossal v[ermin](https://example.com)

DEFENSE
OFFENSE
STATISTICS
"""

PARENTHESIZED = """# Gremlin, Fuath

This waterlogged gremlin has lobster claws for hands.

Fuath (CR 1)
**XP 400**
CE Tiny [fey](https://example.com) ([aquatic](https://example.com))

DEFENSE
OFFENSE
STATISTICS
"""

SUBHEADING = """# Neh-Thalggu

Contents

* [Neh-Thalggu (CR 8)](#neh-thalggu_cr_8)
* [Brain Collection (Ex)](#brain_collection_ex)

This crab-like nightmare has a lamprey mouth.

#### Neh-Thalggu (CR 8) {#neh-thalggu_cr_8}

**XP 4,800**
 CE Large [aberration](https://example.com)

DEFENSE
OFFENSE
STATISTICS
"""

TABLE_ROW = """# Drider

Contents

* [Poison (Ex)](#poison_ex)

|  |  |
| --- | --- |
| **Drider** | **CR 7** |

**XP 3,200**
CE Large [aberration](https://example.com)

DEFENSE
OFFENSE
STATISTICS
"""

CRAMMED_CELL = """# Trench Newt

*This inky figure appears to be a giant newt.*

|  |  |  |
| --- | --- | --- |
| **Trench Newt** | **CR 5   **XP 1,600**   CE Large [aberration](https://example.com) ( [aquatic](https://example.com))   **Init** +3 |

DEFENSE
OFFENSE
STATISTICS
"""

MYTHIC = """# Adaro, Mythic

Mythic Adaro CR 4/MR 1

**XP 1,200**
NE Medium [monstrous humanoid](https://example.com) ([aquatic](https://example.com), [mythic](https://example.com))

DEFENSE
OFFENSE
STATISTICS
"""

COMPANION = """# Dire Rat Companion Level 4+

Dire Rat Animal Companion Level 4+
**XP —**
N Small [animal](https://example.com)

DEFENSE
OFFENSE
STATISTICS
"""

CATEGORY_PAGE = """# Devils

Contents

* [Devil Traits](#devil_traits)

**Subpages**

* [Archdevil](https://www.d20pfsrd.com/bestiary/monster-listings/outsiders/devil/archdevil/)

## Devil Traits

Devils are lawful evil outsiders.
"""


class TestHasStatblock:

    def test_statblock_page(self):
        assert has_statblock(WOLF)

    def test_category_page(self):
        assert not has_statblock(CATEGORY_PAGE)

    def test_needs_all_three_dividers(self):
        assert not has_statblock("# X\n\nDEFENSE\n\nOFFENSE\n")


class TestParseStatblockHeader:

    def test_single_line_name_and_cr(self):
        header = parse_statblock_header(WOLF)
        assert header.name == "Wolf"
        assert header.cr == "1"
        assert header.type_line == "N Medium animal"

    def test_name_differs_from_h1(self):
        header = parse_statblock_header(NALFESHNEE)
        assert header.name == "Nalfeshnee"
        assert header.cr == "14"
        assert header.type_line == "CE Huge outsider (chaotic, demon, evil, extraplanar)"

    def test_name_and_cr_on_separate_lines(self):
        header = parse_statblock_header(SPLIT_LINES)
        assert header.name == "Black Scorpion"
        assert header.cr == "15"

    def test_parenthesized_cr(self):
        header = parse_statblock_header(PARENTHESIZED)
        assert header.name == "Fuath"
        assert header.cr == "1"
        assert header.type_line == "CE Tiny fey (aquatic)"

    def test_subheading_with_anchor_id(self):
        header = parse_statblock_header(SUBHEADING)
        assert header.name == "Neh-Thalggu"
        assert header.cr == "8"

    def test_two_cell_table_row(self):
        header = parse_statblock_header(TABLE_ROW)
        assert header.name == "Drider"
        assert header.cr == "7"

    def test_crammed_table_cell(self):
        header = parse_statblock_header(CRAMMED_CELL)
        assert header.name == "Trench Newt"
        assert header.cr == "5"
        assert header.type_line == "CE Large aberration ( aquatic)"

    def test_mythic_rank(self):
        header = parse_statblock_header(MYTHIC)
        assert header.name == "Mythic Adaro"
        assert header.cr == "4/MR 1"

    def test_no_cr_line_returns_none(self):
        assert parse_statblock_header(COMPANION) is None

    def test_toc_entries_are_not_names(self):
        """The TOC line '* [Neh-Thalggu (CR 8)](#...)' must not be read as the header."""
        header = parse_statblock_header(SUBHEADING)
        assert header.name == "Neh-Thalggu"


class TestNameHelpers:

    def test_split_parenthetical(self):
        assert split_parenthetical("Bearded Devil (Barbazu)") == ("Bearded Devil", "Barbazu")
        assert split_parenthetical("Devil, Barbazu (Bearded Devil)") == ("Devil, Barbazu", "Bearded Devil")
        assert split_parenthetical("Wolf") == ("Wolf", None)

    def test_flip_comma_name(self):
        assert flip_comma_name("Demon, Nalfeshnee") == "Nalfeshnee Demon"
        assert flip_comma_name("Crab, Giant") == "Giant Crab"
        assert flip_comma_name("Wolf") is None
        assert flip_comma_name("Dragonfly, Giant, Nymph") is None

    def test_alternate_name_vs_qualifier(self):
        assert is_alternate_name("Barbazu", is_common)
        assert is_alternate_name("Nemesis Devil", is_common)
        assert is_alternate_name("Killer Whale", is_common)
        assert not is_alternate_name("Giant", is_common)
        assert not is_alternate_name("Envy", is_common)
        assert not is_alternate_name("Hybrid Form", is_common)
        assert not is_alternate_name("Variant Advanced Basilisk", is_common)
        assert not is_alternate_name("CR 1/2", is_common)
        assert not is_alternate_name("Cat, Great", is_common)
        assert not is_alternate_name("", is_common)


class TestTitleAndAliases:

    def test_plain_name_has_no_aliases(self):
        assert monster_title_and_aliases("Wolf", "Wolf", is_common) == ("Wolf", [])

    def test_comma_h1_is_flipped(self):
        assert monster_title_and_aliases("Demon, Nalfeshnee", "Nalfeshnee", is_common) == (
            "Nalfeshnee", ["Nalfeshnee Demon"]
        )

    def test_h1_flip_matching_the_name_is_dropped(self):
        assert monster_title_and_aliases("Mephit, Earth", "Earth Mephit", is_common) == ("Earth Mephit", [])

    def test_alternate_name_parenthetical_leaves_the_title(self):
        title, aliases = monster_title_and_aliases(
            "Devil, Barbazu (Bearded Devil)", "Bearded Devil (Barbazu)", is_common
        )
        assert title == "Bearded Devil"
        assert aliases == ["Barbazu", "Devil, Barbazu", "Barbazu Devil"]

    def test_h1_parenthetical_alternate_name(self):
        title, aliases = monster_title_and_aliases("Cetacean, Orca (Killer Whale)", "Orca", is_common)
        assert title == "Orca"
        assert "Killer Whale" in aliases

    def test_qualifier_parenthetical_stays_in_title(self):
        title, aliases = monster_title_and_aliases(
            "Lycanthrope, Weretiger", "Weretiger (Human Form)", is_common
        )
        assert title == "Weretiger (Human Form)"
        assert aliases == ["Weretiger", "Weretiger Lycanthrope"]

    def test_common_word_parenthetical_is_not_an_alias(self):
        title, aliases = monster_title_and_aliases("Envyspawn", "Sinspawn (Envy)", is_common)
        assert title == "Sinspawn (Envy)"
        assert aliases == ["Sinspawn"]

    def test_h1_itself_is_never_an_alias(self):
        _, aliases = monster_title_and_aliases("Trollhound, Rock", "Trollhound", is_common)
        assert "Trollhound, Rock" not in aliases
        assert aliases == ["Rock Trollhound"]


class TestProcessMarkdownMonster:

    URL = "https://www.d20pfsrd.com/bestiary/monster-listings/outsiders/demon/nalfeshnee/"

    def test_title_is_statblock_name_and_anchor_is_h1(self):
        manifest = process_markdown_monster(NALFESHNEE, self.URL, is_common_word=is_common)
        section = manifest["sections"][0]
        assert section["title"] == "Nalfeshnee"
        assert section["anchor_heading"] == "# Demon, Nalfeshnee"
        assert section["id"] == "nalfeshnee"
        assert section["keywords"] == []
        assert section["aliases"] == ["Nalfeshnee Demon"]

    def test_description_carries_cr_and_type(self):
        manifest = process_markdown_monster(NALFESHNEE, self.URL, is_common_word=is_common)
        description = manifest["sections"][0]["description"]
        assert description.startswith(
            "Monster statblock for Nalfeshnee (CR 14), CE Huge outsider (chaotic, demon, evil, extraplanar):"
        )

    def test_falls_back_to_h1_without_cr_line(self):
        url = "https://www.d20pfsrd.com/bestiary/monster-listings/animals/rat/dire-rat/dire-rat-companion-level-4/"
        manifest = process_markdown_monster(COMPANION, url, is_common_word=is_common)
        section = manifest["sections"][0]
        assert section["title"] == "Dire Rat Companion Level 4+"
        assert section["aliases"] == []
        assert section["description"].startswith("Monster statblock for Dire Rat Companion Level 4+:")

    def test_rejects_page_without_statblock(self):
        with pytest.raises(ValueError):
            process_markdown_monster(
                CATEGORY_PAGE,
                "https://www.d20pfsrd.com/bestiary/monster-listings/outsiders/devil/",
                is_common_word=is_common,
            )


PAIZO_HTML = """<html><head><title>Aatheriexa – d20PFSRD</title></head><body>
<a class="bread-parent" href="/bestiary/">Bestiary</a>
<p>Aatheriexas weigh approximately 150 pounds.</p>
<div class="section15">
<div>Section 15: Copyright Notice</div>
<div>
<p><a href="http://example.com">Pathfinder Roleplaying Game Bestiary 5</a> © 2015, Paizo Inc.; Authors: Dennis Baker.</p>
</div>
</div>                                  <!--div style="clear:both"></div-->
<div class="right-sidebar"><p>Paizo news feed</p></div>
</body></html>"""

THIRD_PARTY_HTML = """<html><head><title>Abyssal Harvester – d20PFSRD</title></head><body>
<a class="bread-parent" href="/bestiary/">Bestiary</a>
<div class="section15">
<div>Section 15: Copyright Notice</div>
<div>
<p>Abyssal Harvester from the Tome of Horrors Complete, Copyright 2011, Necromancer Games, Inc.</p>
</div>
</div>                                  <!--div style="clear:both"></div-->
<div class="right-sidebar"><p>Paizo news feed</p></div>
</body></html>"""

TOC_THEN_COPYRIGHT_HTML = """<html><head><title>Rorkoun – d20PFSRD</title></head><body>
<ul><li><a href="#s15">Section 15: Copyright Notice – Pathfinder 32: Rivers Run Red</a></li></ul>
<p>statblock...</p>
<h2 id="s15">Section 15: Copyright Notice – Pathfinder 32: Rivers Run Red</h2>
<p>Pathfinder Adventure Path #32 © 2010, Paizo Publishing, LLC</p>
<div class="article-edit-link"></div>
</body></html>"""

NO_COPYRIGHT_HTML = """<html><head><title>Wolf – d20PFSRD</title></head><body>
<p>Wolves sit at the top of the food chain.</p>
<div class="right-sidebar"><p>Paizo news feed</p></div>
</body></html>"""


class TestThirdPartyDetection:

    def test_paizo_copyright_is_first_party(self):
        assert not is_third_party_html(PAIZO_HTML)

    def test_non_paizo_copyright_is_third_party(self):
        assert is_third_party_html(THIRD_PARTY_HTML)

    def test_sidebar_text_is_not_part_of_the_copyright(self):
        """'Paizo' in the sidebar must not rescue a third-party page."""
        assert "Paizo" not in copyright_text(THIRD_PARTY_HTML)

    def test_last_marker_wins_over_toc_entry(self):
        assert copyright_text(TOC_THEN_COPYRIGHT_HTML).strip().startswith("Section 15")
        assert not is_third_party_html(TOC_THEN_COPYRIGHT_HTML)

    def test_no_copyright_block_is_first_party(self):
        assert copyright_text(NO_COPYRIGHT_HTML) is None
        assert not is_third_party_html(NO_COPYRIGHT_HTML)

    def test_3pp_in_title(self):
        html = PAIZO_HTML.replace("Aatheriexa – d20PFSRD", "Aatheriexa (3pp) – d20PFSRD")
        assert is_third_party_html(html)

    def test_3pp_in_breadcrumb(self):
        html = PAIZO_HTML.replace('>Bestiary</a>', '>Tome of Horrors (3pp)</a>')
        assert is_third_party_html(html)


class TestContentFilters:

    def test_filters_off_by_default(self):
        assert passes_content_filters({}, THIRD_PARTY_HTML, CATEGORY_PAGE)

    def test_first_party_only(self):
        entry = {"first_party_only": True}
        assert passes_content_filters(entry, PAIZO_HTML, WOLF)
        assert not passes_content_filters(entry, THIRD_PARTY_HTML, WOLF)

    def test_require_statblock(self):
        entry = {"require_statblock": True}
        assert passes_content_filters(entry, PAIZO_HTML, WOLF)
        assert not passes_content_filters(entry, PAIZO_HTML, CATEGORY_PAGE)

    def test_missing_page_fails_closed(self):
        assert not passes_content_filters({"require_statblock": True}, None, None)


class TestBestiaryExcludes:

    def test_templates_subtree(self):
        url = "https://www.d20pfsrd.com/bestiary/monster-listings/templates/skeleton-cr-1/"
        assert matches_relative_exclude(url, "*/templates/*")
        assert not matches_relative_exclude(
            "https://www.d20pfsrd.com/bestiary/monster-listings/undead/skeleton/", "*/templates/*"
        )

    def test_summoned_creature_variants(self):
        url = "https://www.d20pfsrd.com/bestiary/monster-listings/animals/canines/wolf/summoned-creature-wolf/"
        assert matches_relative_exclude(url, "*/summoned-creature-*/")
        assert not matches_relative_exclude(
            "https://www.d20pfsrd.com/bestiary/monster-listings/animals/canines/wolf/", "*/summoned-creature-*/"
        )
