# Scraper

Scripts for discovering URLs from d20pfsrd.com, scraping HTML, and converting to markdown.

## URL Discovery

### Fetching URLs from Sitemap

```bash
# Fetch all page URLs from sitemap
poetry run python scraper/fetch_sitemap_urls.py --pages-only

# Include taxonomy sitemaps
poetry run python scraper/fetch_sitemap_urls.py

# Also crawl category pages for additional discovery
poetry run python scraper/fetch_sitemap_urls.py --crawl
```

Output: `sitemap_urls.txt` with all discovered URLs.

Note: The d20pfsrd server returns HTTP 404 status codes but still serves valid sitemap XML content. The script handles this by parsing response content regardless of status code.

### Filtering URLs

```bash
# Show what would be filtered (dry run)
poetry run python scraper/filter_urls.py --stats

# Filter and save
poetry run python scraper/filter_urls.py -i scraper/sitemap_urls.txt -o scraper/filtered_urls.txt
```

Current exclusion patterns:
- `/3rd-party`, `3pp-` - Third-party publisher content
- `/extras/` - Community creations, review queues
- `/work-area/` - Internal work pages
- `/alternative-rule-systems/` - Third-party systems, except the allow-listed Paizo subtree below
- `/other-rules/` - Ultimate Campaign and Ultimate Intrigue optional subsystems (downtime, kingdom building, hero points, mass combat...)
- `/subscribe/`, `/gaming-accessories/`, `/d20pfsrd-com-publishing-products/` - Non-rules content
- Third-party archetypes detected by checking for `paizo` in archetype folder paths

`ALLOW_PREFIXES` re-admits first-party subtrees inside an excluded area: `/alternative-rule-systems/paizo-rules-systems/occult-adventures/` (the Occult Adventures hardcover: six classes, their archetypes, psychic magic, occult rules). Inside an allowed subtree the global patterns do not apply; `ALLOWED_SUBTREE_EXCLUDES` drops the third-party folders that sit beside the Paizo ones there (rituals from other publishers, Legendary Games, Necromancers of the Northwest, SHM Publishing, Paizo Fans United), and third-party archetype folders are caught as everywhere else. Mythic Adventures sits in the same `paizo-rules-systems` folder and stays excluded as an optional system.

The site returns HTTP 410 to requests without a browser User-Agent; `scrape_html.py` sends one. A sitemap fetched in October 2026 listed 45,430 page URLs against the 41,959 in `sitemap_urls.txt` from January 2026; only the Occult Adventures URLs have been added to the URL lists since.

## HTML Scraping

```bash
# Scrape all filtered URLs (stores in html_cache.db)
poetry run python scraper/scrape_html.py

# Use more workers for faster scraping
poetry run python scraper/scrape_html.py --workers 5

# Check progress
poetry run python scraper/scrape_html.py --stats

# Retrieve cached HTML for a specific URL
poetry run python scraper/scrape_html.py --get "https://www.d20pfsrd.com/feats/combat-feats/power-attack-combat/"
```

## Markdown Conversion

Convert cached HTML to clean markdown:

```bash
# Convert all cached HTML to markdown
poetry run python scraper/convert_to_markdown.py

# Get markdown for a specific URL
poetry run python scraper/convert_to_markdown.py --get "https://www.d20pfsrd.com/feats/combat-feats/power-attack-combat/"

# Preview conversion without saving
poetry run python scraper/convert_to_markdown.py --preview URL

# Check conversion stats
poetry run python scraper/convert_to_markdown.py --stats

# Force re-convert all pages
poetry run python scraper/convert_to_markdown.py --force
```

Content extraction:
- Starts at first `<h1>` tag
- Stops at copyright section (`div.section15`) or sidebar fallback (`div.right-sidebar`, etc.)
- Preserves links (useful for LLM context)
- Preserves HTML anchor IDs in headings using `{#anchor_id}` syntax (e.g., `#### Spell Combat (Ex) {#spell_combat_ex}`)
- Use `strip_links(markdown)` when generating embeddings to avoid confusing semantic search

The anchor ID preservation enables direct fragment-based link resolution in the RAG system. When a URL like `#spell_combat_ex` is resolved, the vector store can look up the exact section by anchor ID instead of relying on fuzzy heading text matching.

Programmatic usage:
```python
from scraper.convert_to_markdown import MarkdownCache, strip_links

cache = MarkdownCache()
markdown = cache.get_markdown("https://www.d20pfsrd.com/...")

# For embeddings, strip links
text_for_embedding = strip_links(markdown)
```

## HTML Analysis

Analyze cached HTML to test content extraction heuristics:

```bash
# Analyze all cached pages
poetry run python scraper/analyze_html.py

# Show pages missing h1 tags or copyright sections
poetry run python scraper/analyze_html.py --show-missing-h1
poetry run python scraper/analyze_html.py --show-missing-copyright

# Show pages with very short content
poetry run python scraper/analyze_html.py --show-short 200

# Show pages with multiple h1 tags
poetry run python scraper/analyze_html.py --show-multi-h1
```

Reports statistics on:
- H1 tag presence (starting point for content extraction)
- Copyright section presence (ending point for content extraction)
- Content length distribution when converted to markdown

## URL Analysis

Analyze URL path hierarchy to understand content distribution:

```bash
# Tree view with counts
poetry run python scraper/analyze_urls.py

# Limit depth and minimum count
poetry run python scraper/analyze_urls.py --max-depth 2 --min-count 10

# Flat view sorted by count
poetry run python scraper/analyze_urls.py --flat --sort-by-count

# Analyze a URL file instead of database
poetry run python scraper/analyze_urls.py -i scraper/filtered_urls.txt
```
