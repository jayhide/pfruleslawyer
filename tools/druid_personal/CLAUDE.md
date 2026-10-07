# Druid Personal-Range Spell Filter

Standalone utility that scans the scraped spell corpus in `scraper/html_cache.db`
and lists Druid spells whose range is exactly `personal`.

## Files

- `filter_druid_personal.py` - Script that parses cached spell markdown and filters.
- `druid_personal_spells.tsv` - Generated output (regenerated on each run).

## Usage

```bash
poetry run python tools/druid_personal/filter_druid_personal.py
```

## How it works

For each cached spell page (URLs under `magic/all-spells/`), the script:

1. Finds every `**Level** ...` stanza (a page may contain multiple variants).
2. Checks the class list for `druid N`.
3. Locates the matching `**Range**` line within the same spell block (bounded by the next markdown heading).
4. Keeps the spell only if the range value equals `personal` (case-insensitive, exact match — excludes "personal or touch").

## Purpose

Game analysis utility. Not part of the RAG pipeline.
