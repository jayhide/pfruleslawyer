"""Process markdown rules files to generate section manifests using Claude."""

import json
import re
from pathlib import Path

import anthropic

from .prompts import (
    format_prompt, format_summarize_prompt, format_class_features_prompt,
    MAX_SECTION_CHARS, heading_sizes,
)

# Mapping of source filenames to descriptive names for context
# These names help the LLM understand what kind of rules each source contains
SOURCE_NAMES = {
    "ability-scores.md": "Ability Scores",
    "afflictions.md": "Afflictions (Curses, Diseases, Poisons)",
    "combat.md": "Combat Rules",
    "conditions.md": "Conditions",
    "creature-types.md": "Creature Types & Subtypes",
    "exploration-movement.md": "Exploration & Movement",
    "glossary.md": "Glossary & Common Terms",
    "magic.md": "Magic Rules",
    "skills.md": "Skills Overview",
    "special-abilities.md": "Special Abilities",
    "universal-monster-rules.md": "Universal Monster Rules",
    "space-reach-threatened-area-templates.md": "Space, Reach and Threatened Area Templates",
    "special-materials.md": "Special Materials",
    "weapons.md": "Weapons",
    "magic-weapons.md": "Magic Weapons",
    "magic-armor.md": "Magic Armor",
    "wondrous-items.md": "Wondrous Items"
}

# Categories that use template-based naming: "Category: Item Name"
# Maps subdirectory name to display category name
CATEGORY_TEMPLATES = {
    "skills": "Skill",
    "spells": "Spell",
    "feats": "Feat",
    "class": "Class"
}

# Description templates by category for template mode (no LLM needed)
# Used when mode="template" in preprocess_config.json
# Output budget for full-mode chunking (thinking tokens count against it)
FULL_MODE_MAX_TOKENS = 32768

CATEGORY_DESCRIPTION_TEMPLATES = {
    "Spells": "Full description of the spell {title}, including casting time, components, range, and effects.",
    "Feats": "Complete rules for the feat {title}, including prerequisites and benefits.",
    "Archetypes": "Complete description of the {title} archetype, including altered or replaced class features.",
    "Wondrous Items": "Full description of the wondrous item {title}, including aura, caster level, slot, price, and effects.",
    "Weapons": "Statistics and description of the weapon {title}, including cost, damage, critical, range, weight, type, and special qualities.",
    "Weapon Special Abilities": "The magic weapon special ability {title}: its price as a bonus equivalent, aura, caster level, effect, and construction requirements.",
    "Armor Special Abilities": "The magic armor or shield special ability {title}: its price as a bonus equivalent, aura, caster level, effect, and construction requirements.",
    "Cleric Domains": "The {title}: its granted powers by cleric level and its domain spells.",
    "Arcane Schools": "The wizard {title}: its school powers by level and, for a focused school, the power it replaces.",
    "Arcane Discoveries": "The wizard arcane discovery {title}: prerequisites and benefit.",
    "Oracle Mysteries": "The oracle {title}: class skills, bonus spells, revelations and final revelation.",
    "Oracle Curses": "The oracle {title}: its penalty and the benefits gained at 5th, 10th and 15th level.",
    "Cavalier Orders": "The cavalier {title}: its edicts, challenge benefit, skills and order abilities.",
    "Samurai Orders": "The samurai {title}: its edicts, challenge benefit, skills and order abilities.",
    "Inquisitions": "The inquisitor {title}: its granted powers, as an alternative to a domain.",
    "Bardic Masterpieces": "The bardic masterpiece {title}: prerequisites, cost, effect and use.",
    "Skald Sagas": "The skald saga {title}: prerequisites, cost, effect and use.",
    "Slayer Talents": "The slayer talent {title}: its benefit and any prerequisites.",
    "Ninja Tricks": "The ninja trick {title}: its benefit and any prerequisites.",
    "Shaman Spirits": "The shaman {title}: its spirit magic spells, hexes, spirit animal, and spirit abilities.",
    "Psychic Disciplines": "The psychic {title}: its phrenic pool ability, discipline spells and discipline powers.",
    "Emotional Foci": "The spiritualist phantom emotional focus {title}: skills, saves and the phantom's abilities by level.",
    "Templates": "The {title}: how it is applied to a base creature, the CR adjustment, and the changed statistics and special abilities it grants.",
    "Dragons": "The {title} as a kind: base statistics, the abilities and spell-like abilities it gains by age category, the full text of its special abilities, and its variants.",
    "Specific Magic Weapons": "The specific magic weapon {title}: its aura, caster level, price, enhancement bonus and special abilities, what it does, and its construction requirements.",
    "Specific Magic Armor": "The specific magic armor or shield {title}: its aura, caster level, price, enhancement bonus and special abilities, what it does, and its construction requirements.",
    "Rings": "The magic ring {title}: its aura, caster level, price, what it does, and its construction requirements.",
    "Rods": "The magic rod {title}: its aura, caster level, price, what it does, and its construction requirements.",
    "Traits": "The character trait or drawback {title}: its benefit (or drawback) and any requirement.",
    "Staves": "The magic staff {title}: its aura, caster level, price, the spells it holds and their charge costs, and its construction requirements.",
}


def get_source_name(source_path: str) -> str:
    """Get the descriptive source name for a file.

    Args:
        source_path: Path relative to project root (e.g., 'rules/skills/acrobatics.md')

    Returns:
        Descriptive name based on:
        - Category template for subdirectories (e.g., "Skill: Acrobatics")
        - SOURCE_NAMES mapping for top-level files
        - Fallback to title-cased filename
    """
    parts = source_path.replace("\\", "/").split("/")
    filename = parts[-1]

    # Check if file is in a category subdirectory (e.g., rules/skills/acrobatics.md)
    if len(parts) >= 3:
        subdir = parts[-2]  # e.g., "skills"
        if subdir in CATEGORY_TEMPLATES:
            category = CATEGORY_TEMPLATES[subdir]
            item_name = filename.replace(".md", "").replace("-", " ").title()
            return f"{category}: {item_name}"

    # Check top-level SOURCE_NAMES mapping
    if filename in SOURCE_NAMES:
        return SOURCE_NAMES[filename]

    # Fallback: capitalize and remove extension
    return filename.replace(".md", "").replace("-", " ").title()


def response_text_of(message) -> str:
    """Join the text blocks of an API response.

    Responses may lead with thinking blocks, so ``content[0].text`` is not
    safe; concatenate every text block instead.
    """
    return "".join(
        block.text for block in message.content if getattr(block, "type", None) == "text"
    )


def extract_json_from_response(text: str) -> dict:
    """Extract JSON from LLM response, handling potential markdown code blocks.

    Args:
        text: The raw response text from the LLM

    Returns:
        Parsed JSON as a dictionary

    Raises:
        ValueError: If no valid JSON found in response
    """
    # Try to find JSON in code blocks first
    code_block_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
    if code_block_match:
        return json.loads(code_block_match.group(1))

    # Try to parse the whole response as JSON
    text = text.strip()
    if text.startswith('{'):
        return json.loads(text)

    # Try to find a JSON object anywhere in the text
    json_match = re.search(r'\{.*\}', text, re.DOTALL)
    if json_match:
        return json.loads(json_match.group(0))

    raise ValueError("No valid JSON found in response")


def process_markdown_full(
    client: anthropic.Anthropic,
    content: str,
    source_path: str,
    model: str = "claude-sonnet-5-5",
    timeout: float = 300.0
) -> dict:
    """Process markdown content and generate section manifest (full mode).

    Args:
        client: Anthropic client instance
        content: Markdown content to process
        source_path: Source identifier (e.g., URL or file path)
        model: Claude model to use
        timeout: Request timeout in seconds (default: 300)

    Returns:
        Manifest dictionary with sections

    Raises:
        anthropic.APITimeoutError: If request times out
        anthropic.APIError: If API call fails
        json.JSONDecodeError: If response is not valid JSON
        ValueError: If response is missing required fields
    """
    import sys

    # Use basename for filename context
    filename = source_path.rstrip("/").split("/")[-1]
    if not filename.endswith(".md"):
        filename = f"{filename}.md"

    # Format the prompt
    prompt = format_prompt(content, filename, source_path)
    messages = [{"role": "user", "content": prompt}]

    # Call Claude API. The budget covers thinking as well as the JSON; the
    # 566k-character Animal Companions page needed more than 16k tokens.
    message = client.messages.create(
        model=model,
        max_tokens=FULL_MODE_MAX_TOKENS,
        timeout=timeout,
        messages=messages,
    )
    if message.stop_reason == "max_tokens":
        raise ValueError(
            f"Response truncated at {FULL_MODE_MAX_TOKENS} output tokens; "
            "raise FULL_MODE_MAX_TOKENS or trim the page with a markdown modification"
        )
    response_text = response_text_of(message)

    # Extract and parse JSON
    manifest = extract_json_from_response(response_text)

    # Validate basic structure
    if "sections" not in manifest:
        raise ValueError("Response missing 'sections' field")

    # Chapter-scale sections are split deterministically afterwards (see
    # splitter.py); asking the LLM to redo them lost coverage in practice.
    oversized = find_oversized_sections(content, manifest["sections"])
    if oversized:
        names = ", ".join(f"{title} ({size:,} chars)" for title, size in oversized)
        print(f"  Oversized sections (will be split): {names}", file=sys.stderr)

    # Ensure metadata is set correctly
    manifest["file"] = filename
    manifest["source_path"] = source_path
    manifest["source_name"] = get_source_name(source_path)

    return manifest


def find_oversized_sections(
    markdown: str,
    sections: list[dict],
    max_chars: int = MAX_SECTION_CHARS,
) -> list[tuple[str, int]]:
    """Find manifest sections that are over the size limit and splittable.

    A section is reported when the content under its anchor heading exceeds
    ``max_chars`` and that heading has sub-headings to split at. Sections
    whose anchor cannot be found are ignored (the extractor reports those).

    Args:
        markdown: The source markdown the manifest was built from
        sections: Manifest section dicts with 'anchor_heading'

    Returns:
        List of (title, size_in_chars) for offending sections
    """
    sizes = {
        heading_line.strip(): (size, has_sub)
        for _, heading_line, size, has_sub in heading_sizes(markdown)
    }
    oversized = []
    for section in sections:
        anchor = section.get("anchor_heading", "").strip()
        if anchor in sizes:
            size, has_sub = sizes[anchor]
        else:
            # Anchor may be given without a trailing {#id}; match on text
            stripped = re.sub(r'\s*\{#[^}]+\}\s*$', '', anchor)
            candidates = [
                v for k, v in sizes.items()
                if re.sub(r'\s*\{#[^}]+\}\s*$', '', k) == stripped
            ]
            if not candidates:
                continue
            size, has_sub = candidates[0]
        if size > max_chars and has_sub and not section.get("end_at_heading"):
            oversized.append((section.get("title", anchor), size))
    return oversized


def extract_title_from_markdown(content: str) -> tuple[str, str]:
    """Extract the H1 title and anchor heading from markdown content.

    Returns:
        Tuple of (title, anchor_heading)
    """
    match = re.search(r'^(# .+)$', content, re.MULTILINE)
    if match:
        anchor_heading = match.group(1)
        title = anchor_heading[2:]  # Remove "# " prefix
        return title, anchor_heading
    return "Unknown", "# Unknown"


def strip_feat_suffix(title: str) -> str:
    """Strip feat type suffix like (Combat), (Achievement) from title.

    Examples:
        "Combat Reflexes (Combat)" -> "Combat Reflexes"
        "Crane Style (Combat, Style)" -> "Crane Style"
        "Chainbreaker (Achievement)" -> "Chainbreaker"
    """
    return re.sub(r'\s*\([^)]+\)\s*$', '', title)


def strip_ability_type_suffix(title: str) -> str:
    """Strip ability type suffix (Ex), (Sp), or (Su) from title.

    These indicate extraordinary, spell-like, or supernatural abilities
    and are not part of the ability name for search purposes.

    Examples:
        "Flamboyant Arcana (Ex)" -> "Flamboyant Arcana"
        "Arcane Accuracy (Su)" -> "Arcane Accuracy"
        "Some Ability (Sp)" -> "Some Ability"
    """
    return re.sub(r'\s*\((Ex|Sp|Su)(?:\s*[;,/]\s*[^)]*)?\)\s*$', '', title)


def strip_trailing_parenthetical(title: str) -> str:
    """Strip a trailing parenthetical qualifier from a title.

    For option pages whose H1 carries a type or source tag that a question
    never includes: "Ancients' Flight (Oratory)", "Juju (PZO9436)",
    "Bodyguard (Companion Archetype)".
    """
    return re.sub(r'\s*\([^)]*\)\s*$', '', title).strip()


def strip_markdown_footnote(title: str) -> str:
    """Strip footnote asterisks ("Bleeding Attack\\* (Ex)", "Bleeding Attack*").

    d20pfsrd marks talents shared between classes with an asterisk, which the
    markdown conversion escapes; it is not part of the name.
    """
    title = re.sub(r'(\\\*)+', '', title)
    return re.sub(r'\*+\s*$', '', title).strip()


def apply_title_suffix(name: str, suffix: str | None) -> str:
    """Append suffix to a bare option name unless the name already ends with it.

    "Battle" + "Mystery" -> "Battle Mystery"; "Doubt Oracle Curse" + "Curse"
    is unchanged. Single-word option names ("Battle", "Cloud", "Air") would
    otherwise match that word anywhere in a question.
    """
    if not suffix:
        return name
    if name.lower().endswith(suffix.lower()):
        return name
    return f"{name} {suffix}"


def process_markdown_simple(
    client: anthropic.Anthropic,
    content: str,
    source_path: str,
    model: str = "claude-sonnet-5-5",
    timeout: float = 300.0
) -> dict:
    """Process markdown content as a single section (simple mode).

    Args:
        client: Anthropic client instance
        content: Markdown content to process
        source_path: Source identifier (e.g., URL or file path)
        model: Claude model to use
        timeout: Request timeout in seconds (default: 300)

    Returns:
        Manifest dictionary with a single section

    Raises:
        anthropic.APITimeoutError: If request times out
        anthropic.APIError: If API call fails
        json.JSONDecodeError: If response is not valid JSON
    """
    # Use basename for filename context
    filename = source_path.rstrip("/").split("/")[-1]
    if not filename.endswith(".md"):
        filename = f"{filename}.md"

    # Extract title from the markdown
    title, anchor_heading = extract_title_from_markdown(content)

    # Generate section ID from source path
    section_id = filename.replace(".md", "").replace("-", "_")

    # Format the prompt
    prompt = format_summarize_prompt(content, filename)

    # Call Claude API
    message = client.messages.create(
        model=model,
        max_tokens=4096,
        timeout=timeout,
        messages=[
            {"role": "user", "content": prompt}
        ]
    )

    response_text = response_text_of(message)

    # Extract and parse JSON
    result = extract_json_from_response(response_text)

    # Build the manifest in the standard format
    manifest = {
        "file": filename,
        "source_path": source_path,
        "source_name": get_source_name(source_path),
        "sections": [
            {
                "id": section_id,
                "title": title,
                "anchor_heading": anchor_heading,
                "description": result.get("description", ""),
                "keywords": result.get("keywords", [])
            }
        ]
    }

    return manifest


def strip_title_prefixes(title: str, prefixes: list[str] | tuple[str, ...]) -> str:
    """Drop the first of `prefixes` that `title` starts with (case-insensitive).

    Bestiary template pages label their simple templates "Simple Template:
    Advanced (CR +1)"; the name a question uses is "Advanced".
    """
    for prefix in prefixes:
        if prefix and title.lower().startswith(prefix.lower()):
            return title[len(prefix):].strip()
    return title


def flip_comma_name(name: str) -> str:
    """"Zombie, Juju" -> "Juju Zombie". Names with no comma, or more than one, are left alone."""
    parts = name.split(",")
    if len(parts) != 2 or not parts[1].strip():
        return name
    return f"{parts[1].strip()} {parts[0].strip()}"


def process_markdown_template(
    content: str,
    source_path: str,
    category: str = "Uncategorized",
    title_suffix: str | None = None,
    strip_parenthetical: bool = False,
    alias_templates: list[str] | tuple[str, ...] = (),
    strip_prefixes: list[str] | tuple[str, ...] = (),
    flip_comma: bool = False,
) -> dict:
    """Process markdown without LLM - uses template description.

    No API calls required. Uses H1 header as title and
    category-specific description template. Ideal for categories
    like Spells where there are thousands of pages and a template
    description is sufficient.

    Args:
        content: Markdown content to process
        source_path: Source identifier (e.g., URL or file path)
        category: Category name for selecting description template
        title_suffix: Appended to the page name when it does not already end
            with it ("Battle" -> "Battle Mystery"), so a bare common word is
            not indexed as a title on its own
        strip_parenthetical: Drop a trailing "(...)" qualifier from the H1
            ("Ancients' Flight (Oratory)" -> "Ancients' Flight")
        alias_templates: Extra title-index keys built from the bare name,
            e.g. "{name} Oracle" -> "Battle Oracle"
        strip_prefixes: Leading labels to drop from the H1 before the other
            options apply ("Simple Template: Advanced" -> "Advanced")
        flip_comma: Put a comma-inverted name back in speaking order
            ("Zombie, Juju" -> "Juju Zombie")

    Returns:
        Manifest dictionary with a single section
    """
    # Use basename for filename context
    filename = source_path.rstrip("/").split("/")[-1]
    if not filename.endswith(".md"):
        filename = f"{filename}.md"

    # Extract title from the markdown
    title, anchor_heading = extract_title_from_markdown(content)

    # Strip footnote asterisks ("Crippling Strike (Ex\\*)"), then ability type
    # suffixes (Ex), (Sp), (Su) for search
    title = strip_markdown_footnote(title)
    title = strip_ability_type_suffix(title)

    # Strip feat type suffix for search (but keep anchor_heading for navigation)
    if category == "Feats":
        title = strip_feat_suffix(title)
    if strip_parenthetical:
        title = strip_trailing_parenthetical(title)
    title = strip_title_prefixes(title, strip_prefixes)
    if flip_comma:
        title = flip_comma_name(title)

    # Option pages named by a bare word get a qualifying suffix; the bare
    # name also seeds any aliases ("{name} Oracle")
    name = title
    title = apply_title_suffix(name, title_suffix)
    aliases = []
    for alias_template in alias_templates:
        alias = alias_template.format(name=name).strip()
        # An alias that merely extends the title ("Doubt Oracle Curse Oracle
        # Curse") is a name nobody uses
        if not alias or alias.lower().startswith(title.lower()) or alias in aliases:
            continue
        aliases.append(alias)

    # Generate section ID from source path
    section_id = filename.replace(".md", "").replace("-", "_")

    # Get description template for category
    template = CATEGORY_DESCRIPTION_TEMPLATES.get(
        category,
        "Rules and description for {title}."
    )
    description = template.format(title=title)

    # Build manifest - no keywords needed for template mode
    section = {
        "id": section_id,
        "title": title,
        "anchor_heading": anchor_heading,
        "description": description,
        "keywords": []
    }
    if aliases:
        section["aliases"] = aliases
    if title != name:
        # The H1 is the bare name; indexing it as a title would undo the suffix
        section["index_anchor"] = False
    return {
        "file": filename,
        "source_path": source_path,
        "source_name": get_source_name(source_path),
        "sections": [section]
    }


def slugify(text: str, max_length: int = 60) -> str:
    """Convert text to snake_case slug.

    Args:
        text: Text to convert
        max_length: Maximum length of resulting slug

    Returns:
        Snake_case slug suitable for use as an ID
    """
    text = text.lower()
    text = re.sub(r'[^\w\s]', '', text)  # Remove punctuation
    text = re.sub(r'\s+', '_', text)     # Spaces to underscores
    text = re.sub(r'_+', '_', text)      # Collapse multiple underscores
    text = text.strip('_')
    return text[:max_length]


# FAQ keyword extraction. A Paizo FAQ question often opens with a topic label
# ("Item Creation Feats: Does having a caster level from..."); the label and
# the question's noun phrases are the terms a rules question shares with it.
FAQ_TOPIC_MAX_CHARS = 70
FAQ_MAX_KEYWORDS = 12
# One-word noun phrases that say nothing about which FAQ this is
FAQ_GENERIC_WORDS = frozenset({
    'place', 'rule', 'term', 'purpose', 'instance', 'example', 'way', 'case',
    'thing', 'something', 'anything', 'question', 'answer', 'effect', 'bonus',
    'time', 'level', 'character', 'creature', 'ability', 'spell', 'feat',
    'check', 'roll', 'action', 'attack', 'damage', 'description', 'page',
    'core rulebook', 'rulebook', 'text', 'part', 'kind', 'type', 'sort',
})
# A short FAQ answer ("No.") is no description of the entry on its own
FAQ_SHORT_ANSWER_CHARS = 40

_NOUN_CHUNK_NLP = None


def _noun_chunk_nlp():
    """spaCy pipeline with the dependency parser, which noun chunks need.

    The search Lemmatizer loads the same model without the parser, so FAQ
    processing keeps its own instance.
    """
    global _NOUN_CHUNK_NLP
    if _NOUN_CHUNK_NLP is None:
        import spacy
        _NOUN_CHUNK_NLP = spacy.load("en_core_web_sm", disable=["ner"])
    return _NOUN_CHUNK_NLP


_QUESTION_OPENER = re.compile(
    r"^(what|how|does|do|can|is|are|if|when|which|why|who|where|should|would|will|could|did|was|were|i|my)\b",
    re.IGNORECASE,
)


def faq_topic(question: str) -> str | None:
    """The topic label a FAQ question opens with, if it has one.

    "Item Creation Feats: Does having a caster level..." -> "Item Creation Feats".
    A label is the text before the first colon when that text is short and
    is not itself a question (no "?" and no opening question word).
    """
    head, sep, rest = question.partition(":")
    head = head.strip()
    if not sep or not rest.strip() or not head or len(head) > FAQ_TOPIC_MAX_CHARS or "?" in head:
        return None
    if _QUESTION_OPENER.match(head):
        return None
    return head


def extract_faq_keywords(question: str) -> list[str]:
    """Keywords for a FAQ entry: its topic label and the question's noun phrases.

    The topic label ("Size increases and effective size increases") is kept
    whole and also split on commas and and/or into its parts. Each noun
    phrase of the question is kept minus its determiners, pronouns and stop
    words ("my actual size" -> "actual size"); a one-word phrase is dropped
    when it is a generic rules word ("effect", "bonus", "rules"). Keywords
    are lowercased, deduplicated, and capped at ``FAQ_MAX_KEYWORDS``.

    Args:
        question: The FAQ question text

    Returns:
        List of keyword phrases
    """
    keywords: list[str] = []

    def add(phrase: str) -> None:
        phrase = phrase.strip(" ,.;:\"'\u201c\u201d\u2018\u2019()").lower()
        if phrase and phrase not in keywords and len(keywords) < FAQ_MAX_KEYWORDS:
            keywords.append(phrase)

    topic = faq_topic(question)
    if topic:
        add(topic)
        for part in re.split(r",\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+", topic):
            add(part)

    doc = _noun_chunk_nlp()(question)
    for chunk in doc.noun_chunks:
        tokens = [
            t for t in chunk
            if not (t.is_stop or t.is_punct or t.pos_ in ("DET", "PRON", "NUM"))
        ]
        if not tokens:
            continue
        if len(tokens) == 1 and tokens[0].lemma_.lower() in FAQ_GENERIC_WORDS:
            continue
        add(" ".join(t.text for t in tokens))

    return keywords


def process_markdown_faq(
    markdown: str,
    source_path: str,
    source_name: str = "Paizo FAQ"
) -> dict:
    """Process FAQ markdown into one section per Q&A pair.

    FAQ markdown format (from extract_faq_markdown):
        ## Question text here?

        Answer text here.

        ---

        ## Next question?
        ...

    No LLM call required - pure Python parsing.

    Args:
        markdown: Markdown content with ## questions and answers
        source_path: Source URL or file path
        source_name: Display name for the source

    Returns:
        Manifest dictionary with one section per Q&A pair
    """
    sections = []

    # Split on --- separator or ## headings
    # This handles both "---" separated and consecutive "## " sections
    qa_pairs = re.split(r'\n---\n+|\n(?=## )', markdown)

    for qa in qa_pairs:
        qa = qa.strip()
        if not qa:
            continue

        # Extract question (## heading) and answer
        match = re.match(r'^## (.+?)\n\n(.+)', qa, re.DOTALL)
        if match:
            question, answer = match.groups()
            question = question.strip()
            answer = answer.strip()

            # Generate slugified ID
            slug = slugify(question)
            section_id = f"faq_{slug}"

            # The description is the answer; a short answer ("No.") says
            # nothing on its own, so the question is appended to it.
            if len(answer) <= FAQ_SHORT_ANSWER_CHARS:
                description = f"{answer} ({question})"
            else:
                description = answer
            if len(description) > 150:
                description = description[:147].strip() + "..."

            sections.append({
                "id": section_id,
                "title": question,
                "anchor_heading": f"## {question}",
                "description": description,
                "keywords": extract_faq_keywords(question)
            })

    # Use URL path segment as filename
    filename = source_path.rstrip("/").split("/")[-1]
    if not filename.endswith(".md"):
        filename = f"{filename}.md"

    return {
        "file": filename,
        "source_path": source_path,
        "source_name": source_name,
        "sections": sections
    }


def extract_toc_from_markdown(markdown: str) -> str:
    """Extract the Table of Contents block from class markdown.

    The TOC is typically formatted as:
        Contents
        + [Class skills](#class_skills)
        + [Class Features](#class_features)
          - [Spell Combat (Ex)](#spell_combat_ex)
          ...

    Args:
        markdown: Full markdown content

    Returns:
        The TOC block as a string, or empty string if not found
    """
    lines = markdown.split('\n')
    toc_lines = []
    in_toc = False

    for line in lines:
        # Look for TOC start
        if line.strip().lower() == 'contents':
            in_toc = True
            toc_lines.append(line)
            continue

        if in_toc:
            # TOC entries start with +, -, or * followed by [
            if re.match(r'^\s*[-+*]\s+\[', line):
                toc_lines.append(line)
            elif line.strip() == '':
                # Allow blank lines within TOC
                continue
            else:
                # End of TOC
                break

    return '\n'.join(toc_lines)


def get_heading_level(line: str) -> int | None:
    """Get heading level from a markdown line."""
    match = re.match(r'^(#{1,6})\s+', line)
    if match:
        return len(match.group(1))
    return None


def extract_class_features(markdown: str, class_name: str) -> list[dict]:
    """Extract individual class features from markdown.

    Identifies H4 headings (####) as class features and extracts their content.

    Args:
        markdown: Full markdown content
        class_name: Name of the class for ID prefixing

    Returns:
        List of feature dicts with 'id', 'title', 'anchor_heading', 'content'
    """
    lines = markdown.split('\n')
    features = []
    current_feature = None
    current_lines = []

    class_prefix = slugify(class_name)

    for i, line in enumerate(lines):
        # Check for H4 heading (class feature)
        match = re.match(r'^(####)\s+(.+)$', line)
        if match:
            # Save previous feature if exists
            if current_feature:
                current_feature['content'] = '\n'.join(current_lines).strip()
                if current_feature['content']:
                    features.append(current_feature)

            heading_text = match.group(2).strip()
            # Strip anchor ID for title
            title_clean, anchor_id = heading_text, None
            anchor_match = re.match(r'^(.+?)\s*\{#([^}]+)\}\s*$', heading_text)
            if anchor_match:
                title_clean = anchor_match.group(1).strip()
                anchor_id = anchor_match.group(2)

            # Generate ID from anchor or title
            if anchor_id:
                feature_id = f"{class_prefix}_{anchor_id}"
            else:
                feature_id = f"{class_prefix}_{slugify(title_clean)}"

            current_feature = {
                'id': feature_id,
                'title': title_clean,
                'anchor_heading': f"#### {heading_text}",
                'content': ''
            }
            current_lines = [line]
        elif current_feature:
            # Check for same or higher level heading (end of feature)
            level = get_heading_level(line)
            if level is not None and level <= 4:
                # Save current feature
                current_feature['content'] = '\n'.join(current_lines).strip()
                if current_feature['content']:
                    features.append(current_feature)
                current_feature = None
                current_lines = []
            else:
                current_lines.append(line)

    # Don't forget the last feature
    if current_feature:
        current_feature['content'] = '\n'.join(current_lines).strip()
        if current_feature['content']:
            features.append(current_feature)

    return features


# H3 blocks of a class page that every class has. Their headings are indexed
# as titles only in qualified form ("Requirements (Mystic Theurge)"): the
# bare heading would make "requirements" a title key shared by 128 prestige
# classes.
CLASS_HEADING_MIN_CHARS = 80
CLASS_GENERIC_HEADINGS = frozenset({"requirements", "class skills", "class features"})


def class_heading_metadata(heading: str, class_name: str) -> tuple[str, list[str]]:
    """Template description and keywords for an H3 block of a class page.

    Used when no LLM metadata is available for the block (the class
    manifests were backfilled without one in October 2026) and as the
    fallback when the LLM skips an id.
    """
    key = heading.lower()
    cls = class_name.lower()
    if key == "requirements":
        return (
            f"Requirements to qualify for the {class_name} prestige class: the skill ranks, "
            f"feats, spellcasting or other prerequisites a character needs before taking its first level.",
            ["requirements", "prerequisites", "qualify", f"{cls} requirements", cls],
        )
    if key == "class skills":
        return (
            f"Class skills and skill ranks per level of the {class_name} class, "
            f"with its level progression table (base attack bonus, saves, special abilities).",
            ["class skills", "skill ranks", f"{cls} class skills", cls],
        )
    if key == "class features":
        return (f"Introduction to the class features of the {class_name}.", ["class features", cls])
    return (f"The {heading} section of the {class_name} class.", [key, cls])


def extract_class_heading_sections(markdown: str, class_name: str) -> list[dict]:
    """Extract the H3 blocks of a class page as sections.

    A class page is an H1 with H3 headings (Requirements, Class Skills, Class
    Features, and for some classes further option lists such as the
    fighter's Advanced Armor Training) whose class features are H4
    headings. ``extract_class_overview()`` stops at the first H3 and
    ``extract_class_features()`` takes only H4s, so the text directly under
    an H3 was never indexed: no prestige class had its Requirements or
    Class Skills (with the level table) in the index.

    Each H3 with at least ``CLASS_HEADING_MIN_CHARS`` of text before the next
    heading of any level becomes a section bounded by that next heading.

    Args:
        markdown: Full markdown content
        class_name: Name of the class for ID prefixing and titles

    Returns:
        List of section dicts with 'id', 'title', 'anchor_heading',
        'end_at_heading', 'description', 'keywords', 'index_anchor' and
        'content' (the block's text, for the LLM metadata prompt)
    """
    lines = markdown.split('\n')
    heading_lines = [i for i, line in enumerate(lines) if get_heading_level(line) is not None]
    class_prefix = slugify(class_name)
    sections = []

    for n, idx in enumerate(heading_lines):
        if get_heading_level(lines[idx]) != 3:
            continue
        end = heading_lines[n + 1] if n + 1 < len(heading_lines) else len(lines)
        body = '\n'.join(lines[idx + 1:end]).strip()
        if len(body) < CLASS_HEADING_MIN_CHARS:
            continue

        heading_text = lines[idx][3:].strip()
        title_clean, anchor_id = heading_text, None
        anchor_match = re.match(r'^(.+?)\s*\{#([^}]+)\}\s*$', heading_text)
        if anchor_match:
            title_clean = anchor_match.group(1).strip()
            anchor_id = anchor_match.group(2)
        title_clean = title_clean.rstrip(':').strip()  # "Alternate Requirements:"

        description, keywords = class_heading_metadata(title_clean, class_name)
        sections.append({
            'id': f"{class_prefix}_{anchor_id or slugify(title_clean)}",
            'title': f"{title_clean} ({class_name})",
            'anchor_heading': lines[idx],
            'end_at_heading': lines[end] if end < len(lines) else None,
            'description': description,
            'keywords': keywords,
            'index_anchor': title_clean.lower() not in CLASS_GENERIC_HEADINGS,
            'content': '\n'.join(lines[idx:end]).strip(),
        })

    return sections


def extract_class_overview(markdown: str, class_name: str) -> dict | None:
    """Extract the class overview section (intro through before Class Skills).

    Args:
        markdown: Full markdown content
        class_name: Name of the class

    Returns:
        Feature dict with overview content, or None if not found
    """
    lines = markdown.split('\n')
    start_idx = None
    end_idx = None

    # Find H1 (class title)
    for i, line in enumerate(lines):
        if re.match(r'^#\s+' + re.escape(class_name), line, re.IGNORECASE):
            start_idx = i
            break

    if start_idx is None:
        return None

    # Find first H3 (usually "Class skills" or "Class Features")
    for i in range(start_idx + 1, len(lines)):
        if re.match(r'^###\s+', lines[i]):
            end_idx = i
            break

    if end_idx is None:
        end_idx = len(lines)

    content = '\n'.join(lines[start_idx:end_idx]).strip()
    if not content:
        return None

    class_prefix = slugify(class_name)
    return {
        'id': f"{class_prefix}_overview",
        'title': f"{class_name} (Class Overview)",
        'anchor_heading': f"# {class_name}",
        'end_at_heading': lines[end_idx] if end_idx < len(lines) else None,
        'content': content
    }


def process_markdown_class(
    client: anthropic.Anthropic,
    markdown: str,
    source_path: str,
    source_name: str | None = None,
    model: str = "claude-sonnet-5-5",
    timeout: float = 300.0
) -> dict:
    """Process class markdown into feature-based sections.

    Uses predictable class document structure to identify sections,
    then calls Claude to generate descriptions and keywords for each feature.

    Args:
        client: Anthropic client instance
        markdown: Markdown content to process
        source_path: Source identifier (e.g., URL or file path)
        source_name: Optional display name for the source
        model: Claude model to use
        timeout: Request timeout in seconds

    Returns:
        Manifest dictionary with multiple sections (one per feature)
    """
    # Extract class name from markdown
    title, anchor_heading = extract_title_from_markdown(markdown)

    # Generate filename for manifest
    filename = source_path.rstrip("/").split("/")[-1]
    if not filename.endswith(".md"):
        filename = f"{filename}.md"

    # Extract TOC
    toc_content = extract_toc_from_markdown(markdown)

    # Extract overview section
    overview = extract_class_overview(markdown, title)

    # Extract class features (H4 headings) and the H3 blocks above them
    # (Requirements, Class Skills with the level table, option lists)
    features = extract_class_features(markdown, title)
    heading_sections = extract_class_heading_sections(markdown, title)

    # Build sections list starting with overview
    sections = []

    if overview:
        sections.append({
            'id': overview['id'],
            'title': overview['title'],
            'anchor_heading': overview['anchor_heading'],
            'end_at_heading': overview.get('end_at_heading'),
            'description': f"Overview of the {title} class including role, alignment, hit die, and starting wealth.",
            'keywords': [title.lower(), 'class', 'hit die', 'role', 'alignment']
        })

    # Call Claude to generate descriptions and keywords for features and
    # H3 blocks; the H3 blocks fall back to their template metadata
    if features or heading_sections:
        prompt = format_class_features_prompt(title, heading_sections + features)

        message = client.messages.create(
            model=model,
            max_tokens=8192,
            timeout=timeout,
            messages=[{"role": "user", "content": prompt}]
        )

        response_text = response_text_of(message)
        result = extract_json_from_response(response_text)
        feature_metadata = result.get('features', {})

        for block in heading_sections:
            metadata = feature_metadata.get(block['id'], {})
            sections.append({
                'id': block['id'],
                'title': block['title'],
                'anchor_heading': block['anchor_heading'],
                'end_at_heading': block['end_at_heading'],
                'description': metadata.get('description', block['description']),
                'keywords': metadata.get('keywords', block['keywords']),
                'index_anchor': block['index_anchor'],
            })

        for feature in features:
            metadata = feature_metadata.get(feature['id'], {})
            sections.append({
                'id': feature['id'],
                'title': f"{feature['title']} ({title})",
                'anchor_heading': feature['anchor_heading'],
                'description': metadata.get('description', f"Rules for the {feature['title']} class feature."),
                'keywords': metadata.get('keywords', [feature['title'].lower()])
            })

    # Build manifest
    manifest = {
        'file': filename,
        'source_path': source_path,
        'source_name': source_name or f"Class: {title}",
        'category': 'Classes',
        'toc_content': toc_content,
        'sections': sections
    }

    return manifest


def extract_alternate_traits(markdown: str) -> list[dict]:
    """Extract H4 trait headings from Alternate Racial Traits section.

    Assumes bullets have been converted to headings by modification layer.
    Handles duplicate trait names by appending numeric suffixes.

    Args:
        markdown: Markdown with traits already converted to H4 headings

    Returns:
        List of dicts with 'id', 'title', 'anchor_heading' keys
    """
    lines = markdown.split('\n')
    traits = []

    # Find start of Alternate Racial Traits section
    section_start = None
    for i, line in enumerate(lines):
        if re.match(r'^###\s+Alternate Racial Traits', line):
            section_start = i
            break

    if section_start is None:
        return traits

    # Find section end (next H3 or higher)
    section_end = len(lines)
    for i in range(section_start + 1, len(lines)):
        if re.match(r'^#{1,3}\s+', lines[i]):
            section_end = i
            break

    # Track seen anchor IDs to handle duplicates
    seen_ids: dict[str, int] = {}

    # Extract H4 headings in section
    for i in range(section_start + 1, section_end):
        line = lines[i]
        match = re.match(r'^####\s+(.+?)(?:\s*\{#([^}]+)\})?\s*$', line)
        if match:
            title = match.group(1).strip()
            anchor_id = match.group(2)
            if not anchor_id:
                anchor_id = slugify(title)

            # Handle duplicate anchor IDs by appending suffix
            if anchor_id in seen_ids:
                seen_ids[anchor_id] += 1
                unique_anchor_id = f"{anchor_id}_{seen_ids[anchor_id]}"
            else:
                seen_ids[anchor_id] = 1
                unique_anchor_id = anchor_id

            traits.append({
                'title': title,
                'anchor_id': unique_anchor_id,
                'anchor_heading': line.strip()
            })

    return traits


def process_markdown_race(
    markdown: str,
    source_path: str,
    source_name: str | None = None
) -> dict:
    """Process race markdown into manifest sections.

    Creates:
    - One section for Standard Racial Traits
    - One section per Alternate Racial Trait (after bullet->heading transform)
    - One section for Favored Class Options

    No LLM required - uses template descriptions.

    Args:
        markdown: Markdown content (should have traits transformed to headings)
        source_path: Source URL or file path
        source_name: Display name for the source (e.g., "Race: Elf")

    Returns:
        Manifest dictionary with sections
    """
    # Extract race name from H1 title
    title, _ = extract_title_from_markdown(markdown)
    race_name = title

    # Generate filename for manifest
    filename = source_path.rstrip("/").split("/")[-1]
    if not filename.endswith(".md"):
        filename = f"{filename}.md"

    race_prefix = slugify(race_name)
    sections = []

    # 1. Standard Racial Traits section - uses "Races" category (semantic search)
    if re.search(r'^###\s+Standard Racial Traits', markdown, re.MULTILINE):
        sections.append({
            'id': f"{race_prefix}_standard_racial_traits",
            'title': f"{race_name} Standard Racial Traits",
            'anchor_heading': "### Standard Racial Traits",
            'category': 'Races',
            'description': f"Standard racial traits for {race_name}, including ability scores, size, type, speed, and innate abilities.",
            'keywords': [race_name.lower(), 'racial traits', 'standard', 'ability scores']
        })

    # 2. Alternate Racial Traits - one section per trait
    # Uses "Alternate Racial Traits" category (title-only, no semantic embedding)
    alternate_traits = extract_alternate_traits(markdown)
    for trait in alternate_traits:
        trait_name = trait['title']
        trait_id = f"{race_prefix}_{trait['anchor_id']}"

        sections.append({
            'id': trait_id,
            'title': f"{trait_name} ({race_name} Alternate Racial Trait)",
            'anchor_heading': trait['anchor_heading'],
            'category': 'Alternate Racial Traits',
            'description': f"The {trait_name} alternate racial trait for {race_name}.",
            'keywords': [race_name.lower(), trait_name.lower(), 'alternate racial trait']
        })

    # 3. Favored Class Options section - uses "Races" category (semantic search)
    if re.search(r'^###\s+Favored Class Options', markdown, re.MULTILINE):
        sections.append({
            'id': f"{race_prefix}_favored_class_options",
            'title': f"{race_name} Favored Class Options",
            'anchor_heading': "### Favored Class Options",
            'category': 'Races',
            'description': f"Favored class options available for {race_name} characters, providing bonuses when leveling in their favored class.",
            'keywords': [race_name.lower(), 'favored class', 'favored class options']
        })

    # Build manifest
    return {
        'file': filename,
        'source_path': source_path,
        'source_name': source_name or f"Race: {race_name}",
        'category': 'Races',
        'sections': sections
    }


def process_file(
    client: anthropic.Anthropic,
    file_path: Path,
    output_dir: Path,
    model: str = "claude-sonnet-5-5",
    verbose: bool = False,
    timeout: float = 300.0
) -> bool:
    """Process a single markdown file and generate its section manifest.

    Args:
        client: Anthropic client instance
        file_path: Path to the markdown file
        output_dir: Directory to write manifest files
        model: Claude model to use
        verbose: Whether to print detailed progress
        timeout: Request timeout in seconds (default: 300)

    Returns:
        True if successful, False otherwise
    """
    import sys

    filename = file_path.name
    source_path = f"rules/{filename}"

    if verbose:
        print(f"Processing {filename}...")

    # Read the markdown content
    content = file_path.read_text(encoding="utf-8")

    try:
        manifest = process_markdown_full(client, content, source_path, model, timeout)

        # Write manifest to output file
        output_path = output_dir / f"{file_path.stem}.json"
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

        if verbose:
            print(f"  -> Generated {len(manifest['sections'])} sections")
            print(f"  -> Saved to {output_path}")

        return True

    except anthropic.APITimeoutError:
        print(f"Timeout processing {filename} (exceeded {timeout}s)", file=sys.stderr)
        return False
    except anthropic.APIError as e:
        print(f"API error processing {filename}: {e}", file=sys.stderr)
        return False
    except json.JSONDecodeError as e:
        print(f"JSON parse error for {filename}: {e}", file=sys.stderr)
        return False
    except ValueError as e:
        print(f"Validation error for {filename}: {e}", file=sys.stderr)
        return False


def process_file_simple(
    client: anthropic.Anthropic,
    file_path: Path,
    rules_dir: Path,
    output_dir: Path,
    model: str = "claude-sonnet-5-5",
    verbose: bool = False,
    timeout: float = 300.0
) -> bool:
    """Process a single markdown file in simple mode (whole file = one section).

    Args:
        client: Anthropic client instance
        file_path: Path to the markdown file
        rules_dir: Base rules directory (for computing relative paths)
        output_dir: Directory to write manifest files
        model: Claude model to use
        verbose: Whether to print detailed progress
        timeout: Request timeout in seconds (default: 300)

    Returns:
        True if successful, False otherwise
    """
    import sys

    filename = file_path.name
    # Compute source_path relative to project root (should start with "rules/")
    try:
        relative_path = file_path.relative_to(rules_dir.parent)
        source_path = str(relative_path)
        # Ensure it starts with "rules/"
        if not source_path.startswith("rules/"):
            source_path = f"rules/{source_path}"
    except ValueError:
        source_path = f"rules/{filename}"

    if verbose:
        print(f"Processing {filename} (simple mode)...")

    # Read the markdown content
    content = file_path.read_text(encoding="utf-8")

    try:
        manifest = process_markdown_simple(client, content, source_path, model, timeout)

        # Write manifest to output file
        output_path = output_dir / f"{file_path.stem}.json"
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

        if verbose:
            print(f"  -> Generated 1 section with {len(manifest['sections'][0].get('keywords', []))} keywords")
            print(f"  -> Saved to {output_path}")

        return True

    except anthropic.APITimeoutError:
        print(f"Timeout processing {filename} (exceeded {timeout}s)", file=sys.stderr)
        return False
    except anthropic.APIError as e:
        print(f"API error processing {filename}: {e}", file=sys.stderr)
        return False
    except json.JSONDecodeError as e:
        print(f"JSON parse error for {filename}: {e}", file=sys.stderr)
        return False
    except ValueError as e:
        print(f"Validation error for {filename}: {e}", file=sys.stderr)
        return False
