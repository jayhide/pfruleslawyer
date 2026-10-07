"""Prompt template and schema for LLM-powered section extraction from markdown rules files."""

import re

SECTION_SCHEMA = {
    "type": "object",
    "required": ["file", "source_path", "sections"],
    "properties": {
        "file": {"type": "string", "description": "Filename of the markdown file"},
        "source_path": {"type": "string", "description": "Relative path to the source file"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "title", "anchor_heading", "description", "keywords"],
                "properties": {
                    "id": {"type": "string", "description": "Unique snake_case identifier"},
                    "title": {"type": "string", "description": "Human-readable title"},
                    "anchor_heading": {"type": "string", "description": "Exact markdown heading text including # symbols"},
                    "description": {"type": "string", "description": "Brief description of the rules and terms covered"},
                    "keywords": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Keywords for retrieval matching"
                    }
                }
            }
        }
    }
}

CHUNKING_PROMPT = '''You are analyzing a Pathfinder 1e rules document to identify logical sections for a retrieval-augmented generation (RAG) system.

Your task: Identify self-contained "topics" that should be retrieved together when answering rules questions. Each section should contain everything needed to understand that topic.

## Guidelines

1. **Favor LARGER chunks** that keep related rules together. If rules are part of the same general topic, keep them in one section.

2. **Split only when topics are UNRELATED** - when rules would unlikely be relevant to the same query.

3. Each section must be **SELF-CONTAINED** - include all sub-rules, exceptions, and context needed to fully understand the topic.

4. **Anchor headings**: Identify the markdown heading that starts each section (include the # symbols exactly as they appear).

5. **Keywords**: List keywords / phrases defined in this section.

6. **Size limit**: A section should stay under about {max_section_chars:,} characters. The Document Outline below gives each heading's size including everything nested beneath it. When a heading is over the limit and has sub-headings, do NOT use it as one section: descend and make sections from its sub-headings instead (grouping a few small related ones is fine). A heading may exceed the limit only when it is a single table or list that is meaningless when cut.

## Examples of GOOD chunking:

- "Initiative" as one section including: initiative checks, flat-footed at start of combat, tie-breaking rules, inaction
- "Armor Class" as one section including: calculating AC, touch AC, flat-footed AC, all modifier types
- "Grapple" as one section with all grappling rules together
- "Blinded" condition as one section with all mechanical effects
- Summary gives a quick overview of which rules are explained in the section, ie "Mechanics around initiating and escaping grapples"
- Keywords include a small number of specific technical game terms like "initiative", "flat-footed", "grapple"
- Keywords are terms that would indicate this section should be retrieved if they appeared in a user's search, ie "grapple" for the section relevant to "How do I initiate a grapple?"

## Examples of BAD chunking:

- Using a 70,000-character "Spell Descriptions" heading as one section when it contains separate sub-headings for School, Components, Range, Duration, Saving Throws, etc. - each of those is its own topic and should be its own section
- Splitting "Flat-Footed" away from "Initiative" when they're discussing the same combat concept
- Splitting "Attack Roll" from "Automatic Misses and Hits" - these belong together
- Making each small subsection its own chunk when they're all part of one topic
- Keywords include terms that are too broad and generic to be useful for search, or only incidental to the section, like "attack" mentioned in passing in a section about invisibility, or "magic" in a section about transmutation spells, or "humanoid" in a section on orcs
- **Grouping a list of independent definitions into one giant section** - e.g., creature types or subtypes should each be their OWN section, not lumped together

## Important: Lists of Definitions

When a document contains a LIST of independent definitions (creature types, subtypes, conditions, glossary terms, etc.), each definition should be its OWN section. For example:
- Each creature TYPE (Aberration, Animal, Construct, etc.) = separate section
- Each creature SUBTYPE (Air, Aquatic, Cold, Fire, etc.) = separate section
- Each condition (Blinded, Deafened, etc.) = separate section

Do NOT group 20+ subtypes into a single "Subtypes Overview" section - that makes retrieval useless.

## Output Format

Output valid JSON matching this exact structure. Do not include any text before or after the JSON:

{{
  "file": "{filename}",
  "source_path": "{source_path}",
  "sections": [
    {{
      "id": "snake_case_id",
      "title": "Human Readable Title",
      "anchor_heading": "### Exact Heading Text",
      "description": "Brief description of what rules this section covers",
      "keywords": ["keyword1", "keyword2", "keyword3"]
    }}
  ]
}}

## Document Outline

Each heading with the size of its content (including nested sub-headings). Headings marked OVER LIMIT have sub-headings and must be split.

{outline}

## Document to Analyze

Filename: {filename}

<document>
{markdown_content}
</document>'''

# Sections larger than this (in characters) should be split at their
# sub-headings. Roughly 3,500 tokens; a thorough topic like Grapple is ~10k.
MAX_SECTION_CHARS = 15000


def heading_sizes(markdown_content: str) -> list[tuple[int, str, int, bool]]:
    """Measure the content under each markdown heading.

    Args:
        markdown_content: Full markdown text

    Returns:
        List of (level, heading_line, size_in_chars, has_subheadings) in
        document order. Size covers everything from the heading to the next
        heading of the same or higher level.
    """
    lines = markdown_content.split('\n')
    headings: list[tuple[int, int, str]] = []  # (line_index, level, heading_line)
    for i, line in enumerate(lines):
        match = re.match(r'^(#{1,6})\s+\S', line)
        if match:
            headings.append((i, len(match.group(1)), line.rstrip()))

    # Precompute cumulative character offsets per line
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)

    result = []
    for idx, (start, level, heading_line) in enumerate(headings):
        end_line = len(lines)
        has_sub = False
        for next_start, next_level, _ in headings[idx + 1:]:
            if next_level <= level:
                end_line = next_start
                break
            has_sub = True
        size = offsets[end_line] - offsets[start]
        result.append((level, heading_line, size, has_sub))
    return result


def format_document_outline(markdown_content: str, max_section_chars: int = MAX_SECTION_CHARS) -> str:
    """Render the heading outline with sizes for the chunking prompt."""
    rows = []
    for level, heading_line, size, has_sub in heading_sizes(markdown_content):
        flag = "  <- OVER LIMIT, split at sub-headings" if size > max_section_chars and has_sub else ""
        rows.append(f"{'  ' * (level - 1)}{heading_line}  [{size:,} chars]{flag}")
    return "\n".join(rows) if rows else "(no headings)"


def format_prompt(markdown_content: str, filename: str, source_path: str) -> str:
    """Format the chunking prompt with the given markdown content.

    Args:
        markdown_content: The full text of the markdown file
        filename: The name of the file (e.g., "combat.md")
        source_path: Relative path to the file (e.g., "rules/combat.md")

    Returns:
        The formatted prompt ready to send to the LLM
    """
    return CHUNKING_PROMPT.format(
        markdown_content=markdown_content,
        filename=filename,
        source_path=source_path,
        max_section_chars=MAX_SECTION_CHARS,
        outline=format_document_outline(markdown_content),
    )


SUMMARIZE_PROMPT = '''You are analyzing a Pathfinder 1e rules document to generate metadata for a retrieval-augmented generation (RAG) system.

This document should be treated as a SINGLE section (do not split it). Your task is to generate a description and keywords that will help this document be retrieved when relevant.

## Guidelines

1. **Description**: Write a brief (1-2 sentence) summary of what rules this document covers. Focus on the mechanical aspects that players/GMs would search for.

2. **Keywords**: List the set of specific game terms that should trigger retrieval of this document. Include:
   - The main topic name and common variations
   - Specific uses or applications mentioned

Do not use generic or general terms as keywords, stick to terms that should trigger retrieval of these rules.

## Output Format

Output valid JSON matching this exact structure. Do not include any text before or after the JSON:

{{
  "description": "Brief description of the rules covered",
  "keywords": ["keyword1", "keyword2", "keyword3"]
}}

## Document to Analyze

Filename: {filename}

<document>
{markdown_content}
</document>'''


def format_summarize_prompt(markdown_content: str, filename: str) -> str:
    """Format the summarize prompt for whole-file processing.

    Args:
        markdown_content: The full text of the markdown file
        filename: The name of the file (e.g., "acrobatics.md")

    Returns:
        The formatted prompt ready to send to the LLM
    """
    return SUMMARIZE_PROMPT.format(
        markdown_content=markdown_content,
        filename=filename
    )


CLASS_FEATURES_PROMPT = '''You are analyzing a Pathfinder 1e class document to generate metadata for class features in a retrieval-augmented generation (RAG) system.

I have already identified the individual class features from this document. For each feature, generate a description and keywords that will help it be retrieved when relevant.

## Guidelines

1. **Description**: Write a brief (1-2 sentence) summary of what this class feature does. Focus on the mechanical aspects.

2. **Keywords**: List specific game terms that should trigger retrieval of this feature. Include:
   - The feature name and common abbreviations
   - Mechanical terms (e.g., "concentration check", "full-round action")
   - Related rules concepts the feature interacts with
   - Common questions users might ask about this feature

Do not use generic terms as keywords. Be specific to what makes this feature unique.

## Output Format

Output valid JSON matching this exact structure. Do not include any text before or after the JSON.
The keys in the "features" object are the feature IDs I've provided:

{{
  "features": {{
    "feature_id_1": {{
      "description": "Brief description of what this feature does",
      "keywords": ["keyword1", "keyword2", "keyword3"]
    }},
    "feature_id_2": {{
      "description": "Brief description of what this feature does",
      "keywords": ["keyword1", "keyword2", "keyword3"]
    }}
  }}
}}

## Class Name

{class_name}

## Features to Analyze

{features_list}
'''


def format_class_features_prompt(class_name: str, features: list[dict]) -> str:
    """Format the class features prompt for generating descriptions and keywords.

    Args:
        class_name: Name of the class (e.g., "Magus")
        features: List of feature dicts with 'id', 'title', and 'content' keys

    Returns:
        The formatted prompt ready to send to the LLM
    """
    features_text = []
    for f in features:
        features_text.append(f"### Feature ID: {f['id']}\n**Title**: {f['title']}\n\n{f['content']}")

    return CLASS_FEATURES_PROMPT.format(
        class_name=class_name,
        features_list="\n\n---\n\n".join(features_text)
    )


SUBSECTION_METADATA_PROMPT = '''You are generating metadata for sections of a Pathfinder 1e rules document in a retrieval-augmented generation (RAG) system.

A long chapter has been split at its sub-headings. For each resulting section, write a description and keywords that will help it be retrieved when a rules question concerns it.

## Guidelines

1. **Description**: One or two sentences summarizing what rules the section covers. Focus on mechanics a player or GM would search for. Mention the chapter it belongs to only if that is needed to make sense of it.

2. **Keywords**: Specific game terms defined or governed by this section (e.g. "divine focus", "somatic component", "concentration check"). Include the section name. Do not include generic terms like "magic", "rules", or "combat", and do not include terms that are only mentioned in passing.

## Output Format

Output valid JSON matching this exact structure, with no text before or after it. The keys are the section IDs given below:

{{
  "sections": {{
    "section_id_1": {{
      "description": "Brief description of the rules covered",
      "keywords": ["keyword1", "keyword2"]
    }}
  }}
}}

## Document

{page_title}

## Sections to Analyze

{sections_list}'''


def format_subsection_metadata_prompt(page_title: str, items: list[dict]) -> str:
    """Format the metadata prompt for sections produced by splitting.

    Args:
        page_title: Human-readable name of the source page
        items: Dicts with 'id', 'title', 'parent', and 'content' keys

    Returns:
        The formatted prompt ready to send to the LLM
    """
    blocks = []
    for item in items:
        blocks.append(
            f"### Section ID: {item['id']}\n**Title**: {item['title']}\n"
            f"**Chapter**: {item['parent']}\n\n{item['content']}"
        )
    return SUBSECTION_METADATA_PROMPT.format(
        page_title=page_title,
        sections_list="\n\n---\n\n".join(blocks),
    )
