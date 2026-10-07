# Spell Sorting Utility

Standalone utility for comparing spell lists between Pathfinder classes.

## Files

- `compare_spells.py` - Script to parse and compare spell lists
- `druid_spells.txt` - Druid spell list (levels 0-9)
- `wizard_spells.txt` - Wizard spell list (levels 0-9)

## Usage

```bash
poetry run python tools/spell_sorting/compare_spells.py
```

## Output

The script produces:
- Spells available to both classes (with level comparison)
- Druid-only spells (sorted by level)
- Wizard-only spells (sorted by level)
- Summary statistics

## Spell List Format

Tab-separated columns with level headers:
```
0-Level Druid Spells
Spell Name	Comp.	Description
Create Water	...	...

1st-Level Druid Spells
...
```

## Purpose

Used for game analysis and character planning. This is a standalone utility, not part of the RAG pipeline.
