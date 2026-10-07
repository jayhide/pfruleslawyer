# Tools Directory

Standalone utility scripts not part of the main application.

## Subdirectories

### spell_sorting/
Utility for comparing spell lists between classes.

- `compare_spells.py` - Script to compare spell availability
- `druid_spells.txt` - Druid spell list
- `wizard_spells.txt` - Wizard spell list

Used for game analysis, not part of the RAG pipeline.

### druid_consumed/
Utility that filters cached spells to Druid spells with a consumed (gp-valued) material component.

- `filter_druid_consumed.py` - Parses `scraper/html_cache.db` markdown.
- `druid_consumed_spells.tsv` - Generated output.

Used for game analysis, not part of the RAG pipeline.

### druid_personal/
Utility that filters cached spells to Druid spells whose range is exactly `personal`.

- `filter_druid_personal.py` - Parses `scraper/html_cache.db` markdown.
- `druid_personal_spells.tsv` - Generated output.

Used for game analysis, not part of the RAG pipeline.
