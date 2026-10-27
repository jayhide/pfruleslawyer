# Preprocessing Module

LLM-powered section extraction and manifest generation.

## Files

- `prompts.py` - Prompt templates for LLM-based section extraction
- `processor.py` - Processing functions for different content types
- `splitter.py` - Deterministic splitting of oversized sections
- `monsters.py` - Bestiary statblock pages: header parsing, aliases, the `monster` mode
- `filters.py` - Content filters an entry can ask for (`first_party_only`, `require_statblock`)
- `from_db.py` - Config-driven batch processing from database

## Processing Modes

| Mode | Description | LLM Required |
|------|-------------|--------------|
| `full` | Multiple sections extracted by LLM | Yes |
| `simple` | Single section with LLM summary | Yes |
| `template` | Template-based extraction (spells, feats) | No |
| `faq` | Q&A pair extraction from FAQ pages | No |
| `class` | Class feature extraction with TOC | Yes |
| `race` | Race page extraction (traits, favored class) | No |
| `monster` | One title-only section per bestiary statblock page | No |

## Monster Statblocks

The 6,536 pages under `/bestiary/monster-listings/` are a mix: 3,000-odd first-party statblocks, 2,900 third-party monsters at indistinguishable URLs, category and parent pages without a statblock, 537 templates, and summoned-creature variants. The config entry keeps the first group with two content filters (`filters.py`): `first_party_only` reads the page's Section 15 copyright block from the cached HTML and drops it when no Paizo product is named (also "3pp" in the title or breadcrumbs; pages with no copyright block at all are the core Bestiary and count as first-party), and `require_statblock` wants the DEFENSE/OFFENSE/STATISTICS dividers in the markdown. The copyright check uses the last occurrence of the marker (it can also appear in a page's table of contents) and is a string scan rather than an HTML parse; it gives the same verdict as pfscraper's BeautifulSoup version on all 6,536 bestiary pages and takes under a second for them instead of two minutes.

`monster` mode (`monsters.py`) builds one section per page with no LLM call. The section title is the name printed on the statblock ("Nalfeshnee"), not the page H1 ("Demon, Nalfeshnee"), because a question says the former; the H1 stays the anchor heading, so the whole page is delivered and the H1 is indexed as a second title. `parse_statblock_header()` handles the formats d20pfsrd uses for that header line: "Wolf CR 1", name and "CR 15" on separate lines, "Ettin (CR 6)", a two-cell table row, a sub-heading, and a mythic "CR 4/MR 1"; it agrees with the HTML `p.title` element on 4,759 of 4,817 pages that have one (the rest differ only in HTML entities), and a page with no header line (animal companion statblocks) falls back to the H1. The description carries the CR and the type line ("CE Huge outsider (chaotic, demon, evil, extraplanar)") for the rerankers and the judge.

`monster_title_and_aliases()` adds the other names a question might use as `aliases`, which the title index also answers to: the comma-flipped H1 ("Nalfeshnee Demon", "Giant Crab"), a parenthetical that is an alternate name ("Barbazu" for "Bearded Devil (Barbazu)", which then becomes the title "Bearded Devil"), and a name minus its qualifier. A parenthetical counts as an alternate name when it has no digits or commas, no form/variant word, and, if a single word, is not an English word spaCy knows (`Lemmatizer.is_known_word()`): "Barbazu" and "Kayal" are names, "(Giant)", "(Envy)" and "(Human Form)" are qualifiers and stay in the title. 805 of the 3,086 monsters have aliases. 39 titles are shared by two pages (the same monster at two URLs after a site reorganization, or a variant page whose statblock keeps the base name); both are returned on a match.

## Bestiary Templates (template mode)

The 195 first-party pages under `/bestiary/monster-listings/templates/` (vampire, lich, skeleton, half-dragon, the simple templates, the simple class templates) are excluded from `monster` mode (no statblock) and indexed by a `template` entry of their own under the `Templates` category: one section per page with the whole page as content, titled "Vampire Template", "Advanced Template", "Juju Zombie Template". Unlike the other template-mode categories they are embedded (default category weights), because the body of the page is what answers a question about them. `first_party_only` drops the 341 third-party templates at the same URLs.

The 20 first-party dragon-kind pages (`/dragons/dragon/chromatic-green/`, `/metallic-gold/`, `/imperial-sky/`, `/primal-brine/`...) fail `require_statblock` too, because they carry BASE STATISTICS and the special-ability text rather than a statblock, and are indexed the same way under the `Dragons` category (one embedded section per page, titled "Green Dragon" via `strip_prefixes` and `title_suffix`; `depth: 1` keeps the age-category statblocks under them in `monster` mode).

## Named Magic Items (template mode)

The 815 Paizo pages for specific magic weapons, armor and shields, rings, rods and staves under `/magic-items/` are one title-only section each, like the wondrous items, so that only a question naming the item reaches its text. The entries use the option-page title tools below: `flip_comma` for d20pfsrd's comma-inverted names ("Bullet, Alchemist's", "Ring of Climbing, Improved", "Ioun Stone, Jaundiced Skull"), `strip_parenthetical` for source and variant tags ("(3.5E)", "(MTT)", ("Ring of Summoning Affinity (Aeon)"; the twelve variants share the bare title and keep their full H1 as a second key), and for the metamagic rods `strip_prefixes: ["Metamagic Rod,"]` + `title_suffix: Metamagic Rod` + `alias_templates: ["{name} Rod", "Rod of {name}"]`. `first_party_only` drops the one third-party page (Bloodfeast Shield). Artifacts, relics and legacy items are deliberately left out: most are Adventure Path or Campaign Setting items whose text spoils the adventure. `CATEGORY_DESCRIPTION_TEMPLATES` names the item type in each description ("The magic rod {title}: ...") for the rerankers and the judge. See `docs/content-coverage-audit.md` for what in the magic items chapter is still out (cursed items, intelligent items, item sets, magic plants; artifacts, relics, legacy items and sin runes on purpose).

## Class Option Pages (template mode)

The option pages behind class features (a cleric domain, an oracle mystery, a slayer talent) are indexed title-only by `process_markdown_template()`, one section per page, no LLM. Besides the H1, an entry can shape the title: `title_suffix` qualifies a bare name ("Battle" -> "Battle Mystery"; `apply_title_suffix()` skips names that already end with it), `strip_parenthetical` drops a trailing qualifier (`strip_trailing_parenthetical()`), `strip_prefixes` drops a leading label ("Simple Template: Advanced" -> "Advanced"; `strip_title_prefixes()`), `flip_comma` restores speaking order ("Zombie, Juju" -> "Juju Zombie"; `flip_comma_name()`), and `alias_templates` adds further title-index keys from the bare name ("{name} Oracle" -> "Battle Oracle"; an alias that only extends the title is dropped). A suffixed section carries `index_anchor: false`, which tells the vector store not to index its bare H1 as a title key. Ability tags, including qualified ones like "(Ex; Samsaran)", and footnote asterisks ("Bleeding Attack\*") are always removed (`strip_ability_type_suffix()`, `strip_markdown_footnote()`). `from_db.template_options()` collects these fields from the entry and `get_urls_to_process()` carries them as the fifth element of each URL's tuple. Entries can also take `depth` (`url_depth_below()`): since a glob `*` matches across slashes, `depth: 1` restricts a pattern to a folder's direct children and `depth: 2` to the pages nested one level further (domains vs subdomains). `CATEGORY_DESCRIPTION_TEMPLATES` has a description template per option category for the rerankers.

## Traits (template mode)

The 1,328 first-party character trait and drawback pages under `/traits/` are one title-only section each in the `Traits` category (2026-10-27, for the character builder). The entry takes the pages two levels down (`depth: 2`: `/traits/combat-traits/reactionary/`), drops the H1 qualifier from the title with `strip_parenthetical` ("Sprint (Gnome)" is titled "Sprint", the full H1 stays a title key), keeps `first_party_only`, and excludes the campaign traits, which belong to single Adventure Paths. `CATEGORY_DESCRIPTION_TEMPLATES` describes each as "The character trait or drawback {title}". The trait type (combat, regional, race, drawback...) is read from the URL by the options index, not stored in the manifest.

## Class Pages (class mode)

A class page is an H1 with H3 headings whose class features are H4 headings. `process_markdown_class()` makes one section of the overview (H1 up to the first H3), one per H4 feature (`extract_class_features()`, titled "Bravery (Fighter)"), and, since October 2026, one per H3 block with at least `CLASS_HEADING_MIN_CHARS` (80) of text before the next heading of any level (`extract_class_heading_sections()`, titled "Requirements (Mystic Theurge)", bounded by `end_at_heading`). Before that the text directly under an H3 was dropped: no prestige class had its Requirements in the index, no class its Class Skills block (which holds the level progression table), and the fighter's Advanced Armor/Weapon Training lists were missing. The H3 blocks go to the same LLM metadata call as the features; `class_heading_metadata()` supplies template descriptions and keywords when the LLM skips an id, and was used for all 389 sections backfilled into the existing manifests without an LLM call. The generic headings (`CLASS_GENERIC_HEADINGS`: Requirements, Class Skills, Class Features) set `index_anchor: false`, since indexing the bare heading would make "requirements" a title key shared by 128 prestige classes; a specific H3 ("Advanced Armor Training") keeps its anchor as a title key.

## FAQ Pages (faq mode)

`process_markdown_faq()` makes one section per question, no LLM. The title is the question. Keywords (`extract_faq_keywords()`) are the topic label the Paizo FAQ often opens with ("Item Creation Feats: Does...", kept whole and split on commas and and/or) followed by the question's noun phrases minus determiners, pronouns and stop words ("my actual size" -> "actual size"), with one-word generic phrases ("effect", "bonus", "rules") dropped and at most `FAQ_MAX_KEYWORDS` (12) kept; noun chunks need spaCy's parser, which the search Lemmatizer disables, so this module keeps its own pipeline. The earlier keywords were the first ten non-stopwords of the question, which gave "many", "places", "use" for the ranged-attacks FAQ. The description is the answer, with the question appended when the answer is `FAQ_SHORT_ANSWER_CHARS` (40) or fewer ("No." on its own described 18 entries), truncated to 150 characters.

## Section Size Limit and Deterministic Splitting

The chunking prompt favours large topics, which on chapter-scale pages produced sections of 20k to 300k characters (a 72k "Spell Descriptions" section holding Components, Range, Duration and the rest as sub-headings). `MAX_SECTION_CHARS` (15,000) in `prompts.py` is the limit.

Asking the LLM to re-chunk such pages was tried and rejected: it regrouped sections under new titles whose anchors only covered their first sub-block, silently dropping the disease tracks and every individual disease on the afflictions page. Instead, `splitter.py` splits oversized sections mechanically:

- A section over the limit whose heading has sub-headings is replaced by one section per direct sub-heading (recursively), plus an overview section for any lead-in of 300+ characters before the first sub-heading. The overview keeps the parent's title and id and gets an `end_at_heading`.
- Children partition the parent exactly, so no text is lost. A sub-heading that already has its own section in the manifest is left alone.
- Children under 300 characters are merged with a neighbouring sibling (title "A, B", bounded by `end_at_heading`). If splitting would create 8+ sections with a median under 800 characters (a glossary, a trick list), the section is a definition list and stays whole, like a table. Sections with no sub-headings (bold-paragraph talent lists, big tables) also stay whole.
- Heading text can repeat on a page ("Conjuration" the school and "Conjuration" the spell list). Anchors and the extractor match by `{#id}` when present, and a child whose heading text repeats, or is a single word ("Head", "Web"), gets a title qualified by its parent ("Spells of the Wild: Conjuration") so it does not produce false title matches.
- The LLM writes only descriptions and keywords for the new children (`SUBSECTION_METADATA_PROMPT`, batched 25 at a time, 4,000-character excerpts). On failure the child keeps a title-derived description.

The split runs automatically in `process_url()` for `full`, `simple` and `class` modes, and across existing manifests with `pfrules-preprocess --split-oversized` (use `--dry-run -v` to preview). Categories with `semantic_weight: 0` are skipped because that content is looked up by title and delivered whole.

Full-mode calls allow `FULL_MODE_MAX_TOKENS` (32,768) output tokens, and thinking tokens count against that budget. The 566k-character Animal Companions page (355 headings) produced a 23k-character JSON that was cut off at the old 16k limit, which surfaced as a JSON parse error; a response that stops on `max_tokens` now raises a `ValueError` saying so.

The chunking prompt also receives a **Document Outline** (each heading with its content size, oversized ones flagged) and a size guideline, and `process_markdown_full()` warns when chapter-scale sections come back, but it no longer retries.

## Key Functions

### prompts.py
- `heading_sizes()` - Size of the content under each heading
- `format_document_outline()` - Outline block for the chunking prompt

### processor.py
- `process_markdown_full()` - Full LLM extraction
- `find_oversized_sections()` - Sections over `MAX_SECTION_CHARS` that have sub-headings to split at
- `response_text_of()` - Joins an API response's text blocks (responses may lead with thinking blocks)

### splitter.py
- `split_oversized_sections()` - Deterministic split of a manifest's oversized sections
- `fill_child_metadata()` - LLM descriptions/keywords for new child sections
- `split_manifest()` - Both of the above, in place, for one manifest
- `split_existing_manifests()` - Batch over the manifests directory (`--split-oversized`)
- `process_markdown_simple()` - Single section with summary
- `process_markdown_template()` - No-LLM template processing (`title_suffix`, `strip_parenthetical`, `strip_prefixes`, `flip_comma`, `alias_templates`)
- `strip_trailing_parenthetical()`, `strip_markdown_footnote()`, `apply_title_suffix()` - Title shaping for option pages
- `process_markdown_faq()` - FAQ Q&A extraction; `extract_faq_keywords()`, `faq_topic()` for its keywords
- `process_markdown_class()` - Class document processing; `extract_class_heading_sections()`, `class_heading_metadata()` for the H3 blocks
- `process_markdown_race()` - Race page processing (standard traits, alternate traits, favored class)
- `get_source_name()` - Generate human-readable source names

### monsters.py
- `has_statblock()` - DEFENSE/OFFENSE/STATISTICS dividers present
- `parse_statblock_header()` - Creature name, CR and type line from the top of a statblock
- `monster_title_and_aliases()` - Indexed title plus alternate names (comma flips, parenthetical names)
- `process_markdown_monster()` - One title-only section for a bestiary page (`monster` mode)

### filters.py
- `copyright_text()` - Text of the page's Section 15 block from cached HTML
- `is_third_party_html()` - "3pp" in title/breadcrumbs, or a copyright block naming no Paizo product

### from_db.py
- `load_config()` - Load config from YAML file
- `process_url()` - Process single URL to manifest
- `get_urls_to_process()` - Resolve URLs from config patterns to `(mode, category, source_name, name_prefix, options)`
- `template_options()` - The template title options an entry sets
- `url_depth_below()` - Path segments below a pattern's base, for the `depth` entry option
- `unmatched_entry_urls()` - Exact `url`/`urls` in the config that name no cached page (case, trailing slash); printed by `--stats`
- `is_index_page()` - Check if URL is an index page for auto-exclusion
- `matches_relative_exclude()` - Check if URL matches a relative exclude pattern
- `passes_content_filters()` / `filter_matched_by_content()` - Apply an entry's `first_party_only` / `require_statblock` filters to the cached pages

## Configuration

See `config/preprocess_config.yaml` for URL patterns, modes, and category weights.
