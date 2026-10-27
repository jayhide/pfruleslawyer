# Config Directory

Configuration files for preprocessing and indexing.

## Files

### preprocess_config.yaml

Main configuration for URL processing in YAML format. YAML supports:
- Comments for documentation
- YAML anchors for reducing repetition
- More readable multi-line strings

### markdown_modifications.yaml

Dedicated configuration for markdown content transformations. Loaded by `MarkdownModifier` to apply modifications before preprocessing.

### class_secondary_urls.json

URLs for secondary class features (archetypes, bloodlines, etc.) that need special handling during class document processing.

## Configuration Structure

### Markdown Modifications (markdown_modifications.yaml)

Transforms markdown content before preprocessing. Useful for removing third-party content, mythic variants, or other unwanted sections while keeping the original database content unchanged.

```yaml
modifications:
  # Exact URL match
  - url: https://www.d20pfsrd.com/gamemastering/combat/
    operations:
      - type: remove_section
        start_heading: "## Third-Party Options"
        end_heading: "## Official Content"  # optional

  # Pattern-based (applies to multiple URLs)
  - pattern: https://www.d20pfsrd.com/feats/*/*
    operations:
      - type: remove_section
        start_heading: "## Mythic Version"
```

#### Supported Operations

| Operation | Description | Parameters |
|-----------|-------------|------------|
| `remove_section` | Remove content between headings | `start_heading`, `end_heading` (optional) |
| `remove_lines` | Remove lines matching regex | `pattern` |
| `remove_text` | Remove exact text | `text` |
| `replace` | Regex find-and-replace | `pattern`, `replacement` |
| `transform_traits_to_headings` | Convert bullet traits to headings | `section_heading`, `heading_level` (optional) |

#### Preview Commands

```bash
# Preview modifications for a URL (shows before/after)
poetry run pfrules-preprocess --preview-modifications URL

# List all URLs with configured modifications
poetry run pfrules-preprocess --list-modifications
```

See `src/pfruleslawyer/modification/CLAUDE.md` for detailed operation documentation.

### Disambiguation Rules

Prevents title matches when ambiguous terms appear in specific contexts:
```yaml
disambiguation_rules:
  medium:  # lemmatized key
    negative_contexts:
      - medium armor
      - medium size
```

- Keys are **lemmatized** (lowercase) to match the title index format
- When a query contains any `negative_contexts` phrase, the title match is suppressed
- Use this to prevent false positives like "Medium" archetype matching "medium armor" queries

### Category Weights

Configure search behavior per category. YAML anchors reduce repetition:
```yaml
category_weights:
  _default:
    semantic_weight: 1.0
    keyword_boost: 0.2
    subheading_boost: 0.2
    title_boost: 0.3
    rerank_weight: 0.5

  # Define reusable anchor
  _title_only: &title_only
    semantic_weight: 0.0
    keyword_boost: 0.0
    subheading_boost: 0.0
    title_boost: 1.0
    rerank_weight: 0.5

  # Reference the anchor
  Spells: *title_only
  Feats: *title_only
  Archetypes: *title_only
  Wondrous Items: *title_only   # 1,668 item pages, template mode
  Weapons: *title_only          # 371 weapon description pages, template mode
  Weapon Special Abilities: *title_only   # 178 pages (keen, flaming...), template mode
  Armor Special Abilities: *title_only    # 116 pages (fortification, slick...), template mode
  Monsters: *title_only         # 3,086 statblock pages, monster mode
  Cleric Domains: *title_only   # class feature options: one page per choice
  Rings: *title_only            # named magic items: rings, rods, staves, artifacts...
```

Title-only categories are not embedded and are reached by exact title match. They are the right choice for large sets of short, individually named pages (spells, feats, items, weapons, monsters) whose names are what a question would contain. The magic weapon and armor/shield special abilities ("keen", "fortification") are title-only too: bare names, with `strip_parenthetical` so the two Paizo versions of Sniping both index as "Sniping", and `first_party_only` for the handful of third-party pages in the same folder. A name shared by both lists (Ghost Touch, Spell Storing) or by a spell (Bane) is two exact matches, and the reranker chooses between them. The class feature options (cleric domains and subdomains, arcane schools and discoveries, oracle mysteries and curses, cavalier and samurai orders, inquisitions, bardic masterpieces, skald sagas, slayer talents, ninja tricks, shaman spirits, psychic disciplines, emotional foci) are all title-only; options that d20pfsrd lists on one page (warpriest blessings, oracle curses, witch patrons, ranger combat styles, kineticist wild talents, occultist implements, medium spirits) are `full` mode under `Classes` instead. `docs/content-coverage-audit.md` records what is covered, what is still missing, and what is left out on purpose: in particular the chained (core) barbarian, monk, rogue and summoner are not supported, since the unchained versions are indexed instead. The wondrous item and weapon pages exist so the chapter-scale link tables on the overview pages can be delivered without URLs (see `src/pfruleslawyer/rag/CLAUDE.md`). The named magic items (`Specific Magic Weapons`, `Specific Magic Armor` for armor and shields, `Rings`, `Rods`, `Staves`; 815 Paizo pages added 2026-10-25) are title-only for a different reason: an item's text should reach the judge only when a question names the item, never because a question is about the topic the item touches (a question on falling must not surface the Ring of Feather Falling). Their H1s are shaped like the option pages': `flip_comma` turns "Bullet, Alchemist's" and "Ring of Spell Storing, Minor" into "Alchemist's Bullet" and "Minor Ring of Spell Storing", `strip_parenthetical` drops source and variant tags ("(MTT)", "(Aeon)"), and the metamagic rods use `strip_prefixes` + `title_suffix` + `alias_templates` so "Metamagic Rod, Empower" is "Empower Metamagic Rod" and also answers to "empower rod" and "rod of empower" (so "lesser empower rod" finds it) while the bare feat name is not a key. Variants that share a name after stripping ("Ring of Summoning Affinity" x12, "Mammoth Hide" x3) are all returned on the bare name; the full H1 stays a second title key, so "ring of summoning affinity (aeon)" picks one. Because a longer matched name wins, "ring of freedom of movement" finds the ring and not the spell; the ring page links to the spell for the judge to follow. The rods entry uses `depth: 1` so the metamagic rods (one folder down) get their own entry. Artifacts, relics and legacy items are deliberately not indexed: 160 of the 234 Paizo artifacts and all 13 relics come from Adventure Paths or Campaign Setting books and their text is plot spoilers, and they rarely come up at the table (decision 2026-10-25; see `docs/content-coverage-audit.md`). `tests/unit/test_config_entries.py` checks that every template-mode category in the config has weights and that the item categories have a description template.

Setting `semantic_weight: 0` makes sections metadata-only (faster indexing, title-based retrieval).

The `FAQ` category keeps the default semantic weight with no title or subheading boost (its titles are whole questions) and a `keyword_boost` of 0.1 on the topic-label and noun-phrase keywords `process_markdown_faq()` writes. The vector store also always offers the closest FAQ entries to the reranker (see `src/pfruleslawyer/search/CLAUDE.md`, "FAQ lane").

Not every template-mode category is title-only. The bestiary templates (`Templates`, 195 Paizo pages under `/bestiary/monster-listings/templates/`) are rules pages whose body answers the question ("a vampire reduced to 0 hit points assumes gaseous form"), so they keep the default weights and are embedded; template mode is used only to index each page as one whole section without an LLM call. Their titles are the template name plus "Template" (`strip_parenthetical` drops the "(CR +2)", `strip_prefixes` the "Simple Template:" label, `flip_comma` turns "Zombie, Juju" into "Juju Zombie", `title_suffix` adds "Template"), so a simple template named by a common word ("Giant", "Young", "Advanced") is not a bare title key. The dragon kinds (`Dragons`, the 20 Paizo pages one level under `/bestiary/monster-listings/dragons/dragon/`) are embedded for the same reason: the page above a dragon's age-category statblocks holds the base statistics, the full text of the kind's special abilities, the spell-like abilities by age and the variants, and the monster entry skips it because it has BASE STATISTICS rather than a DEFENSE/OFFENSE/STATISTICS block. `depth: 1` leaves the age-category statblocks to the monster entry, `strip_prefixes` drops the family tag and `title_suffix` adds "Dragon", so "(Chromatic) Green" is indexed as "Green Dragon" (and "Green" alone is not a key); the guardian dragon, a plain statblock with no age categories, is excluded so it stays a monster.

### Entries

URL patterns and their processing configuration:

```yaml
entries:
  # Single URL
  - url: https://www.d20pfsrd.com/gamemastering/combat/
    mode: full
    category: Core Rules
    name: Combat Rules

  # Multiple URLs
  - urls:
      - https://www.d20pfsrd.com/equipment/weapons/
      - https://www.d20pfsrd.com/equipment/armor/
    mode: full
    category: Core Rules

  # Pattern matching
  - pattern: https://www.d20pfsrd.com/magic/all-spells/*
    mode: template
    category: Spells
    name_prefix: Spell
    exclude_index_pages: true
```

#### Entry Fields

| Field | Description |
|-------|-------------|
| `url` | Single exact URL to match (must equal the cached URL: lowercase path, trailing slash; `pfrules-preprocess --stats` warns about ones that match nothing) |
| `urls` | List of exact URLs to match (same rule) |
| `pattern` | Glob pattern with `*` wildcard |
| `mode` | Processing mode (see below) |
| `category` | Category for search weight customization |
| `name` | Human-readable source name |
| `name_prefix` | Prefix prepended to page title (e.g., "Skill: Acrobatics") |
| `exclude` | URLs or patterns to exclude from pattern matches |
| `exclude_index_pages` | Auto-exclude single-char index pages (e.g., /a/, /b/) |
| `first_party_only` | Drop pages whose Section 15 copyright names no Paizo product, or whose title/breadcrumbs say "3pp" (content filter) |
| `require_statblock` | Drop pages without a DEFENSE/OFFENSE/STATISTICS statblock (content filter) |
| `depth` | Keep only URLs exactly this many path segments below the pattern base (`*` matches across slashes; see below) |
| `title_suffix` | Template mode: append to the page name unless it already ends with it ("Battle" -> "Battle Mystery") |
| `strip_parenthetical` | Template mode: drop a trailing "(...)" from the H1 ("Ancients' Flight (Oratory)", "Juju (PZO9436)") |
| `alias_templates` | Template mode: extra title-index keys built from the bare name, e.g. `["{name} Oracle"]` |
| `strip_prefixes` | Template mode: leading labels dropped from the H1 before the other title options ("Simple Template: Advanced" -> "Advanced") |
| `flip_comma` | Template mode: put a comma-inverted name back in speaking order ("Zombie, Juju" -> "Juju Zombie") |

#### Processing Modes

| Mode | Description | LLM Required |
|------|-------------|--------------|
| `full` | Multiple sections extracted by LLM | Yes |
| `simple` | Single section with LLM summary | Yes |
| `template` | Template-based extraction (spells, feats) | No |
| `faq` | Q&A pair extraction from FAQ pages | No |
| `class` | Class feature extraction with TOC | Yes |
| `race` | Race page extraction (traits, favored class) | No |
| `monster` | Bestiary statblock page, titled by the creature's name | No |

#### Depth

A glob `*` matches across slashes, so `paizo-domains/*` matches both `paizo-domains/air-domain/` and `paizo-domains/air-domain/cloud/`. `depth: 1` keeps only the first, `depth: 2` only the second. The cleric domain entry uses this twice: one entry for the domains and one, with `title_suffix: Subdomain`, for the subdomains nested under them. The pattern base page itself is depth 0, so an entry with `depth` never matches it.

#### Template title options

Template mode indexes a page by its H1 alone, and the class option pages are often named by a bare word: a shaman spirit is "Battle", a subdomain is "Cloud", an elemental school is "Air". Indexed as is, each would match that word anywhere in a question. `title_suffix` turns the name into "Battle Spirit", "Cloud Subdomain", "Air Elemental School" (not added when the name already ends with it, so "Doubt Oracle Curse" stays). `alias_templates` adds the other phrasings a question uses as further title-index keys: `"{name} Oracle"` gives "Battle Oracle" for the Battle mystery, `"{name} Phantom"` gives "Anger Phantom" for the Anger emotional focus. An alias that merely extends the title is dropped. `strip_parenthetical` removes a trailing qualifier first, so "Juju (PZO9436)" becomes "Juju Mystery". A suffixed section also sets `index_anchor: false` so the bare H1 is not indexed as a second title key. A suffixed section also sets `index_anchor: false` so the bare H1 is not indexed as a second title key. Ability tags like "(Ex)" or "(Ex; Samsaran)" and footnote asterisks ("Bleeding Attack\*") are always removed. The anchor heading keeps the original H1 for navigation; `source_name` is `name_prefix` plus the H1.

#### Content Filters

`first_party_only` and `require_statblock` look inside the cached page rather than at its URL, because the bestiary gives no URL-level clue: `/outsiders/demon/nalfeshnee/` is Paizo and `/aberrations/adherer-tohc/` is Tome of Horrors, and category pages (`/outsiders/devil/`) sit at the same depths as statblocks. They are applied in `get_urls_to_process()` after pattern matching, so `--stats` reports the filtered count (about 8s for the 6,500 bestiary pages). Relative excludes handle the rest of the bestiary: `*/templates/*` (templates are rules, not statblocks) and `*/summoned-creature-*/` (variants of a monster indexed elsewhere).

#### Exclude Patterns

Excludes can be specified as:

1. **Full URLs** - Exact match:
   ```yaml
   exclude:
     - https://www.d20pfsrd.com/feats/combat-feats/
   ```

2. **Relative patterns** - Match URL suffixes using `*/` prefix:
   ```yaml
   exclude:
     - "*/paizo-alchemist-archetypes/"  # Matches any URL ending with this
   ```

3. **Auto-generated** - Use `exclude_index_pages: true` to auto-exclude:
   - Single-character path segments (e.g., `/all-spells/a/`, `/all-spells/b/`)
   - The base URL of the pattern (without wildcard)

## Example: Complete Entry

```yaml
- pattern: https://www.d20pfsrd.com/skills/*
  mode: simple
  category: Skills
  name_prefix: Skill
  exclude:
    - https://www.d20pfsrd.com/skills/  # Base index page
    - https://www.d20pfsrd.com/skills/background-skills/
    - "*/skills-from-other-publishers/"  # 3rd party content
```

### Traits

The 1,328 first-party trait and drawback pages (`/traits/<type>-traits/<name>/`, `/traits/drawbacks/<name>/`) are one title-only section each in the `Traits` category, added 2026-10-27 for the character builder (`docs/character-builder-plan.md`). The entry uses `depth: 2` (the type folders are depth 1), `strip_parenthetical` (the H1 qualifier, "Sprint (Gnome)" or "Blade of the Society (Rogue, Society)", stays as a second title key) and `first_party_only`. Campaign traits are excluded: each belongs to one Adventure Path. The trait type comes from the URL folder and is a facet of the options index, not part of the title.

## builder_benchmark.yaml

Twenty character goals for the builder (`pfrules-builder-bench`, see `cli/CLAUDE.md`), written 2026-10-27 before any tuning. Each goal has `id`, `goal` (the request as a player would make it), `expect` (option titles a competent survey names; every one must be an indexed option title, which `pfrules-builder-bench --check` verifies), optional `avoid` (titles that match a word of the goal but do not serve it), `level` and `notes`. Matching is by name with case, punctuation and ability tags aside, and the part after a comma also counts ("Goggles, Sniper Goggles" answers to "Sniper Goggles").

## tricky_questions.yaml

A running list of rules questions that were hard to adjudicate at the table, each with a note on what makes it hard. It is not run by anything; it is the pool from which `pfrules-bench` cases are drawn once the sections an answer needs are known. Entries carry `question`, `note`, and an optional `benchmark_case` naming the matching case in `ranking_benchmark.yaml`. Add to it whenever a tricky question comes up.

## community_questions.yaml

Hard rules questions gathered from the community (Paizo FAQ pages, rpg.stackexchange.com, r/Pathfinder_RPG) in October 2026, each with its accepted answer. It is the question set for `pfrules-answer-bench` (see `cli/CLAUDE.md`), which asks each `question` and grades the ruling against `answer` with a second model call. Unlike `tricky_questions.yaml` every entry has a known answer. Fields: `id`, `topic` (combat, magic, options, items, monsters, skills), `question`, `answer`, `rules_needed`, `why_hard`, `confidence` (high: FAQ or near-unanimous; medium: strong majority), `faq_backed` (the answer rests on a Paizo FAQ entry; the FAQs are indexed as `Paizo FAQ` sections, so a miss on one is usually a retrieval failure worth a `ranking_benchmark.yaml` case) and `sources`. All entries are PF1e; 2e, 5e, Mythic, organized-play and third-party material were excluded. `rules_needed` is a starting point for turning an entry into a `pfrules-bench` case.

## ranking_benchmark.yaml

Hard-query cases for `pfrules-bench` (see `cli/CLAUDE.md`). Each case:

```yaml
- name: shield-other
  query: "Can I cast Shield Other on myself?"
  note: why this is hard
  expect:
    - {title: "Shield Other", source: "Spell", top: 1}   # must rank at or above `top`
  reject:
    - {title: "Shield", source: "Spell"}                 # must be absent or below every expect
```

`title` is matched exactly (case-insensitive); `source` is a case-insensitive substring of the source name. `top` defaults to the CLI's `--top` (3).
