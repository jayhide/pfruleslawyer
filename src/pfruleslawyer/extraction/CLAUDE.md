# Extraction Module

Section extraction from manifest files.

## Files

- `extractor.py` - `SectionExtractor` class for loading and searching sections

## Key Class

### SectionExtractor
Loads section manifests from `data/manifests/` and extracts content from markdown.

```python
extractor = SectionExtractor()
sections = extractor.load_all_sections()  # Returns list of Section objects

# Search by text (matches title, description, keywords)
results = extractor.search_by_text("grapple")

# Get specific section by ID
section = extractor.get_section_by_id("flat_footed_condition")
```

## How It Works

1. Loads JSON manifest files from `data/manifests/`
2. For each section in a manifest:
   - Fetches markdown from database (if source is URL) or file
   - Extracts content between anchor headings
   - Returns populated `Section` objects

## Section Boundaries

`extract_section_content(markdown, anchor_heading, end_at_heading=None)`:

- A section starts at its anchor heading. If the anchor carries a `{#id}` the heading is matched by id (heading text can repeat on a page); otherwise by text and level, first occurrence.
- Without `end_at_heading` the section runs to the next heading of the same or higher level.
- With `end_at_heading` it runs to that heading (matched the same way), passing over same-level siblings, so one section can span several sibling headings. Only a strictly higher-level heading cuts it short. Used by overview sections and by the merged sections the preprocessing splitter creates.
