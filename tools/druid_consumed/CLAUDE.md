# Druid Consumed-Material Spell Filter

Standalone utility that scans the scraped spell corpus in `scraper/html_cache.db`
and lists Druid spells whose material component has a gp value (i.e. consumed).

## Files

- `filter_druid_consumed.py` - Script that parses cached spell markdown and filters.
- `druid_consumed_spells.tsv` - Generated output (regenerated on each run).

## Usage

```bash
poetry run python tools/druid_consumed/filter_druid_consumed.py
```

## How it works

For each cached spell page (URLs under `magic/all-spells/`), the script:

1. Finds every `**Level** ...` stanza (a page may contain multiple variants).
2. Checks the class list for `druid N`.
3. Locates the matching `**Components**` line and extracts the `M (...)` parenthetical.
4. Treats any gp value inside that parenthetical as "consumed" (per project convention).

## Purpose

Game analysis utility. Not part of the RAG pipeline.
