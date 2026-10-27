# Content coverage audit (October 2026)

What first-party Pathfinder 1e content from d20pfsrd.com is in the search index, what is scraped but not indexed, and what the URL filter never admitted. The goal is every first-party rule and option a table would ask about; optional subsystems and third-party content stay out.

## Method

Three URL sets were compared, trailing slashes and case normalised:

| Set | Source | Count |
|---|---|---|
| Sitemap | `scraper/sitemap_urls.txt` (fetched January 2026) | 41,959 |
| Filtered and cached | `scraper/filtered_urls.txt`; every one has HTML and markdown in `scraper/html_cache.db` | 24,500 |
| Indexed | distinct `source_file` values in `data/vectordb/sections.json` | 13,461 pages |

Counts below are pages, not sections. The live sitemap (October 2026) has 45,430 URLs; the Occult Adventures subtree is unchanged at 316.

## Covered completely

Spells, feats, Paizo archetypes, wondrous items, magic weapon and armor special abilities, specific magic weapons, armor and shields, rings, rods, staves, weapon descriptions, skills, every configured class and prestige class, core and ARG featured/uncommon races, Paizo monster statblocks and templates, and the chapter pages for combat, conditions, magic, special abilities, afflictions (overview), glossary, ability scores, universal monster rules, creature types, exploration and movement, special materials, armor, weapons, and the potion/scroll/wand/rod/staff/wondrous overview pages.

## Pages the config named but never processed

Six `full`/`class` entries pointed at URLs that match no cached page (`.../CLASSES/ALTERNATE-CLASSES/ninja/` in capitals, `.../barbarian-unchained` without its trailing slash), so the antipaladin, ninja, samurai, unchained barbarian and unchained summoner class pages and the Animal Companions page were silently absent from the index. (The Animal Companions page, once reached, also needed a larger LLM output budget: 355 headings of companion statblocks.) Their archetypes, talents and rage powers were in, which is why the gap did not show up as an empty category. The URLs are corrected and `pfrules-preprocess --stats` now warns about any exact URL that matches nothing. Status: done.

## Gaps and their status

Status key: **done** means indexed; **open** means still to do; **skip** means judged optional or third-party and left out on purpose.

### Class feature options (title-only)

The class manifests describe each feature in a paragraph but the option pages themselves were not indexed.

| Options | Paizo pages | Status |
|---|---|---|
| Cleric domains and subdomains | 39 + 145 | done |
| Wizard arcane schools (classic, focused, elemental) | 50 | done |
| Wizard arcane discoveries | 27 | done |
| Oracle mysteries | 35 | done |
| Oracle curses (overview page plus 5 extras) | 6 | done |
| Cavalier orders | 34 | done |
| Samurai orders | 5 | done |
| Inquisitions | 39 | done |
| Bardic masterpieces | 66 | done |
| Skald sagas | 2 | done |
| Slayer talents and advanced talents | 34 | done |
| Ninja tricks and master tricks | 65 | done |
| Unchained rogue talents and advanced talents | 44 | done |
| Shaman spirits | 16 | done |
| Warpriest blessings (overview, focused, disaster) | 3 | done |
| Animal companion archetypes | 24 | done |
| Witch patrons, witch's familiar, ranger combat styles, cleric variant channeling, vampiric foci | 5 | done |
| Unchained eidolons | 1 | done |
| Kineticist wild talents and elements, medium spirits, occultist implements, psychic disciplines, spiritualist emotional foci | 50 | done (with Occult Adventures) |

### Occult Adventures

Lives under `/alternative-rule-systems/paizo-rules-systems/occult-adventures/`, and `scraper/filter_urls.py` dropped `/alternative-rule-systems/` wholesale, so none of it was scraped. First-party hardcover, not an optional system.

| Content | Pages | Status |
|---|---|---|
| Kineticist, medium, mesmerist, occultist, psychic, spiritualist (class mode) | 6 | done |
| Paizo archetypes for the six classes | 113 | done |
| Psychic magic chapter, occult rules (skill unlocks, rituals, possession, mindscapes, psychic duels, auras, chakras, ley lines, esoteric planes, locations, rewards) | 13 | done |
| Third-party archetypes, rituals from other publishers, Legendary Games elements and disciplines | ~95 | skip |
| Mythic Adventures (same folder) | 376 | skip, optional system |

### Core rules chapters (scraped, not indexed)

| Area | Pages | Why it matters | Status |
|---|---|---|---|
| Magic Items chapter overview, magic item creation | 2 | slots, saving throws, charges, pricing, crafting | done 2026-10-21 (subpage link block, "Making Ordinary Treasures Special" and the Unchained Dynamic Magic Item Creation system removed via `markdown_modifications.yaml`) |
| Magic weapon special abilities, magic armor and shield special abilities | 178 + 116 Paizo pages | "what does keen do" | done (title-only, 2026-10-21) |
| Specific magic weapons, armor and shields | 295 + 133 + 49 Paizo pages | named items | done 2026-10-25 (title-only categories `Specific Magic Weapons` and `Specific Magic Armor`; comma-inverted names flipped, "Bloodfeast Shield" dropped as third-party, the two shadowcraft link pages excluded) |
| Rings, rods, staves | 141 + 106 + 91 | named items; the type overview pages were already in | done 2026-10-25 (title-only; metamagic rods indexed as "Empower Metamagic Rod" with aliases "Empower Rod" and "Rod of Empower"). Of the 815 item pages indexed, 43 are from Adventure Path volumes (29 weapons, 9 rings, 3 armor, 1 rod, 1 staff) and carry some story text; the rest are rulebook, Player Companion or Campaign Setting gear |
| Artifacts (major, minor, metagame), relics, legacy items and their chapter pages | 234 + 13 + 9 + 3 | named items | **skip** (decision 2026-10-25): indexed and then removed the same day. By Section 15 source, 89 artifacts are from Adventure Path volumes, 71 from Campaign Setting books (54 from Artifacts & Legends, which gives each artifact's history and whereabouts) and only 72 from rulebooks (20 Core Rulebook, 31 Ultimate Equipment, 9 Mythic Adventures); all 13 relics are from AP #128 and #141; the legacy items are from the Chronicle of Legends Player Companion. Their text is plot spoilers and they rarely come up at the table. If the rulebook artifacts are ever wanted, a `source` content filter on the Section 15 product line would keep those 72 and drop the rest |
| Cursed items | 1 page, 60 named items as H4 sections | Bag of Devouring, Helm of Opposite Alignment, cursed item effects | open: the page mixes the cursed-item rules (which should be embedded) with the named items (which should be title-only), and category weights are per manifest |
| Intelligent items, magic item sets, magic plants | 3 | ego and personality rules; named sets and plants | open |
| Sin runes | 8 | | skip: tagged 3.5, never updated to PF1 |
| Environmental rules | 1 | falling, drowning, suffocation, heat, cold, fire | done 2026-10-21 (Frog God Games "Hot Terrain Challenges" removed) |
| Character advancement | 1 | XP table, multiclassing, favored class | open |
| Alignment pages | 5 | the alignment chapter | open |
| Gamemastering chapter | 1 | CR and APL, XP and treasure awards | open |
| Equipment root, goods and services, alchemical weapons, firearms, eastern weapons, armor subpages, accessories | ~95 | wealth, gear, alchemical items, firearm rules | open |
| Afflictions subpages (curses, diseases, poison, madness, drugs) | 7 | individual poisons and diseases | open |
| Bestiary monster advancement, creation, cohorts, roles, feats | 6 | adding HD, applying templates | open |
| Bestiary templates (first-party ones) | 195 of 536 | skeleton, zombie, lycanthrope, vampire, advanced, giant | done 2026-10-22 (`Templates` category, template mode, embedded, titled "Vampire Template"; found by the answer benchmark, whose judge had ruled that disintegrate destroys a vampire because the statblock page under `/undead/vampire/` carries the abilities but not the template's "reduced to 0 hp" and slaying rules) |
| Dragon kinds (the page above each dragon's age-category statblocks) | 20 | green dragon, gold dragon, sky dragon, brine dragon: base statistics, special ability text, spell-like abilities by age, variants | done 2026-10-25 (`Dragons` category, template mode, embedded, titled "Green Dragon"; the monster entry skipped them because they carry BASE STATISTICS rather than a DEFENSE/OFFENSE/STATISTICS block, so a judge follow_link to the page failed with "URL not in database" and no search for "green dragon" reached anything but the generic Breath Weapon rule, since the age-category statblocks are title-only) |
| Magic armor and magic weapon rules pages (`magic-items/magic-armor/`, `magic-items/magic-weapons/`) | 2 | an enhancement bonus adds to the armor's armor bonus; magic ammunition and the bow's bonus; activation, caster level and pricing of magic arms | done 2026-10-22 (`full` mode under Core Rules; subpage link lists and the 3rd-party pointer removed via `markdown_modifications.yaml`; found by the answer benchmark, whose judge had stacked a +1 armor enhancement on top of mage armor) |
| Traps and hazards overviews, haunts overview | 3 | | open |
| Spell lists by class, spellbooks, construct building, rare cantrips | 24 | | open |
| Vision and light | 1 | partly covered by exploration-movement; the standalone page adds the Paizo "Illuminating Darkness" blog on light/darkness interactions | done 2026-10-21 |
| Damaging objects, space/reach/area templates | 2 | object hardness tables (a hand-written preamble section in the manifest covers them), reach and diagonals FAQ, creature size table | done 2026-10-21 |

### Character options (scraped, not indexed)

| Area | Pages | Status |
|---|---|---|
| Traits (APG, Ultimate Campaign and later; drawbacks) | 1,328 indexed | done 2026-10-27: title-only `Traits` category (combat, faith, magic, social, race, regional, religion, equipment, family, mount, exemplar traits and drawbacks), `first_party_only`; the 114 campaign traits are left out (each belongs to one Adventure Path) |
| ARG racial archetypes under the core race pages | 27 | open |
| "More races" (android, kasatha, gathlain, ghoran, wyrwood, centaur and others) | 53 | open |
| Retraining, young characters | 2 | open |
| NPC classes (adept, aristocrat, commoner, expert, warrior) | 5 | open |

### Deliberately left out

| Area | Pages | Reason |
|---|---|---|
| `/gamemastering/other-rules/` (downtime, kingdom building, hero points, chases, duels, called shots, wounds and vigor, armor as DR, piecemeal armor, stamina, mass combat, ship combat, siege engines, performance combat) | 136 | Ultimate Campaign and Ultimate Intrigue optional subsystems; dropped by the URL filter. Downtime, siege engines, vehicles and hero points are the ones most likely to come back. |
| Variant magic rules (words of power, spellblights, spell duels, spheres, akashic, pact magic, invocations, sutra) | 542 | optional or third-party; binding outsiders may be worth adding |
| NPC statblocks, unique monsters, fan conversions | 1,551 | not rules |
| Bestiary index pages (alphabetical, CR, terrain) | 44 | navigation |
| Backgrounds, contacts, relationships, retirement, horror characters | 6 | optional |
| Chained (core) barbarian, monk, rogue, summoner | 4 | **Decision (2026-10-23): not supported.** The unchained versions are the ones indexed, and the chained class pages stay out even though they are cached; this is a choice, not a gap to fill. Their archetypes and talents still come from the chained class folders. Rules that differ between the two (the chained monk's flurry forbids natural attacks in addition to it; the unchained text does not) are answered from the unchained version, and a benchmark question that turns on the chained text (`monk-flurry-with-claws`) is expected to miss |
| Skills: background, consolidated, grouped, alternate crafting | 6 | optional |
| Monster classes, 3rd-party anything | | |

## How to add an area

Each gap is a config entry in `config/preprocess_config.yaml`, not a retrieval change. Single-name option pages (a domain, a mystery, a talent) and named items (a ring, an artifact) go in as `template` mode under a title-only category, so that only a question using the name reaches them; chapter pages go in as `full`. d20pfsrd writes some item names comma-inverted ("Bullet, Alchemist's"), which `flip_comma` undoes, and tags others with a source or variant ("(MTT)", "(Aeon)"), which `strip_parenthetical` drops. Pages whose names are a bare common word ("Battle", "Cloud", "Air") take a `title_suffix` so the indexed title is "Battle Mystery" rather than "Battle" (see `config/CLAUDE.md`). Content under `/alternative-rule-systems/` needs the allow-list in `scraper/filter_urls.py` extended and a scrape before the config entry does anything.
