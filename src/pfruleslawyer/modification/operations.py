"""Individual markdown modification operations."""

import re


def remove_section(
    markdown: str,
    start_heading: str,
    end_heading: str | None = None
) -> tuple[str, str | None]:
    """Remove a section from markdown content.

    Removes all content from start_heading until:
    - end_heading if specified, OR
    - The next heading at the same or higher level (fewer # symbols)

    Args:
        markdown: The markdown content to modify
        start_heading: Heading text to start removal (e.g., "## Third-Party Options")
        end_heading: Optional heading text to stop at (not removed)

    Returns:
        Tuple of (modified_markdown, change_description or None if no change)
    """
    lines = markdown.split('\n')

    # Parse start heading level
    start_match = re.match(r'^(#{1,6})\s+(.+)$', start_heading)
    if not start_match:
        return markdown, None

    start_level = len(start_match.group(1))
    start_text = start_match.group(2).strip()

    # Parse end heading if provided
    end_level = None
    end_text = None
    if end_heading:
        end_match = re.match(r'^(#{1,6})\s+(.+)$', end_heading)
        if end_match:
            end_level = len(end_match.group(1))
            end_text = end_match.group(2).strip()

    # Find the start line
    start_idx = None
    for i, line in enumerate(lines):
        heading_match = re.match(r'^(#{1,6})\s+(.+)$', line)
        if heading_match:
            level = len(heading_match.group(1))
            text = heading_match.group(2).strip()
            # Strip anchor IDs like {#id}
            text = re.sub(r'\s*\{#[^}]+\}\s*$', '', text)
            if level == start_level and text == start_text:
                start_idx = i
                break

    if start_idx is None:
        return markdown, None

    # Find the end line
    end_idx = len(lines)
    for i in range(start_idx + 1, len(lines)):
        heading_match = re.match(r'^(#{1,6})\s+(.+)$', lines[i])
        if heading_match:
            level = len(heading_match.group(1))
            text = heading_match.group(2).strip()
            text = re.sub(r'\s*\{#[^}]+\}\s*$', '', text)

            # Check for end_heading match
            if end_text and text == end_text:
                if end_level is None or level == end_level:
                    end_idx = i
                    break

            # Check for same or higher level heading (stops the section)
            if level <= start_level:
                end_idx = i
                break

    # Remove the section
    removed_lines = end_idx - start_idx
    result_lines = lines[:start_idx] + lines[end_idx:]
    result = '\n'.join(result_lines)

    change_desc = f"Removed section '{start_heading}' ({removed_lines} lines)"
    return result, change_desc


def remove_lines(markdown: str, pattern: str) -> tuple[str, str | None]:
    """Remove lines matching a regex pattern.

    Args:
        markdown: The markdown content to modify
        pattern: Regex pattern to match lines

    Returns:
        Tuple of (modified_markdown, change_description or None if no change)
    """
    regex = re.compile(pattern)
    lines = markdown.split('\n')
    original_count = len(lines)

    filtered_lines = [line for line in lines if not regex.search(line)]

    removed_count = original_count - len(filtered_lines)
    if removed_count == 0:
        return markdown, None

    result = '\n'.join(filtered_lines)
    change_desc = f"Removed {removed_count} lines matching pattern '{pattern}'"
    return result, change_desc


def remove_text(markdown: str, text: str) -> tuple[str, str | None]:
    """Remove exact text occurrences.

    Args:
        markdown: The markdown content to modify
        text: Exact text to remove

    Returns:
        Tuple of (modified_markdown, change_description or None if no change)
    """
    if text not in markdown:
        return markdown, None

    count = markdown.count(text)
    result = markdown.replace(text, '')
    change_desc = f"Removed {count} occurrence(s) of text ({len(text)} chars each)"
    return result, change_desc


def replace_text(
    markdown: str,
    pattern: str,
    replacement: str
) -> tuple[str, str | None]:
    """Replace text matching a regex pattern.

    Args:
        markdown: The markdown content to modify
        pattern: Regex pattern to match
        replacement: Replacement text (can use backreferences like \\1)

    Returns:
        Tuple of (modified_markdown, change_description or None if no change)
    """
    regex = re.compile(pattern, re.DOTALL)

    # Count matches first
    matches = regex.findall(markdown)
    if not matches:
        return markdown, None

    result = regex.sub(replacement, markdown)
    change_desc = f"Replaced {len(matches)} match(es) of pattern '{pattern}'"
    return result, change_desc


def slugify(text: str, max_length: int = 60) -> str:
    """Convert text to snake_case slug for use as anchor ID."""
    text = text.lower()
    text = re.sub(r'[^\w\s]', '', text)  # Remove punctuation
    text = re.sub(r'\s+', '_', text)     # Spaces to underscores
    text = re.sub(r'_+', '_', text)      # Collapse multiple underscores
    text = text.strip('_')
    return text[:max_length]


def transform_traits_to_headings(
    markdown: str,
    section_heading: str,
    heading_level: int = 4
) -> tuple[str, str | None]:
    """Transform bullet point traits into headings within a section.

    Converts lines like:
        * **Trait Name**: Description text...
        * **Trait Name (RP cost)**: Description text...
    Into:
        #### Trait Name {#trait_name}

        Description text...

    Args:
        markdown: The markdown content to modify
        section_heading: Heading that starts the section (e.g., "### Alternate Racial Traits")
        heading_level: Level for generated headings (default: 4 for ####)

    Returns:
        Tuple of (modified_markdown, change_description or None if no change)
    """
    lines = markdown.split('\n')

    # Parse section heading level
    heading_match = re.match(r'^(#{1,6})\s+(.+)$', section_heading)
    if not heading_match:
        return markdown, None

    section_level = len(heading_match.group(1))
    section_text = heading_match.group(2).strip()
    # Strip anchor ID if present in search pattern
    section_text = re.sub(r'\s*\{#[^}]+\}\s*$', '', section_text)

    # Find section start
    section_start = None
    for i, line in enumerate(lines):
        line_match = re.match(r'^(#{1,6})\s+(.+)$', line)
        if line_match:
            level = len(line_match.group(1))
            text = line_match.group(2).strip()
            # Strip anchor ID for comparison
            text = re.sub(r'\s*\{#[^}]+\}\s*$', '', text)
            if level == section_level and text == section_text:
                section_start = i
                break

    if section_start is None:
        return markdown, None

    # Find section end (next heading at same or higher level)
    section_end = len(lines)
    for i in range(section_start + 1, len(lines)):
        line_match = re.match(r'^(#{1,6})\s+', lines[i])
        if line_match:
            level = len(line_match.group(1))
            if level <= section_level:
                section_end = i
                break

    # Process lines in section, converting trait bullets to headings
    result_lines = lines[:section_start + 1]  # Include section heading
    trait_count = 0
    heading_prefix = '#' * heading_level

    # Pattern to match trait bullets: * **Trait Name**: or * **Trait Name (RP cost)**:
    # Also handles * **Trait Name** (RP cost): format
    trait_pattern = re.compile(
        r'^\*\s+\*\*([^*]+)\*\*\s*(?:\(([^)]+)\)\s*)?:?\s*(.*)$'
    )

    i = section_start + 1
    while i < section_end:
        line = lines[i]
        match = trait_pattern.match(line)

        if match:
            trait_name = match.group(1).strip()
            rp_cost = match.group(2)  # May be None
            rest_of_line = match.group(3).strip()

            # Generate anchor ID from trait name
            anchor_id = slugify(trait_name)

            # Build the new heading
            new_heading = f"{heading_prefix} {trait_name} {{#{anchor_id}}}"
            result_lines.append('')  # Blank line before heading
            result_lines.append(new_heading)
            result_lines.append('')  # Blank line after heading

            # Build the description line
            if rp_cost:
                desc_line = f"({rp_cost}) {rest_of_line}" if rest_of_line else f"({rp_cost})"
            else:
                desc_line = rest_of_line

            if desc_line:
                result_lines.append(desc_line)

            trait_count += 1
        else:
            result_lines.append(line)

        i += 1

    # Add remaining lines after section
    result_lines.extend(lines[section_end:])

    if trait_count == 0:
        return markdown, None

    result = '\n'.join(result_lines)
    change_desc = f"Transformed {trait_count} trait bullet(s) to H{heading_level} headings in '{section_heading}'"
    return result, change_desc


# Map operation type names to functions
OPERATIONS = {
    "remove_section": remove_section,
    "remove_lines": remove_lines,
    "remove_text": remove_text,
    "replace": replace_text,
    "transform_traits_to_headings": transform_traits_to_headings,
}


def apply_operation(markdown: str, operation: dict) -> tuple[str, str | None]:
    """Apply a single operation to markdown content.

    Args:
        markdown: The markdown content to modify
        operation: Operation dict with 'type' and type-specific parameters

    Returns:
        Tuple of (modified_markdown, change_description or None if no change)

    Raises:
        ValueError: If operation type is unknown or missing required params
    """
    op_type = operation.get("type")
    if not op_type:
        raise ValueError("Operation missing 'type' field")

    if op_type not in OPERATIONS:
        raise ValueError(f"Unknown operation type: {op_type}")

    if op_type == "remove_section":
        start_heading = operation.get("start_heading")
        if not start_heading:
            raise ValueError("remove_section requires 'start_heading'")
        end_heading = operation.get("end_heading")
        return remove_section(markdown, start_heading, end_heading)

    elif op_type == "remove_lines":
        pattern = operation.get("pattern")
        if not pattern:
            raise ValueError("remove_lines requires 'pattern'")
        return remove_lines(markdown, pattern)

    elif op_type == "remove_text":
        text = operation.get("text")
        if not text:
            raise ValueError("remove_text requires 'text'")
        return remove_text(markdown, text)

    elif op_type == "replace":
        pattern = operation.get("pattern")
        replacement = operation.get("replacement")
        if not pattern:
            raise ValueError("replace requires 'pattern'")
        if replacement is None:
            raise ValueError("replace requires 'replacement'")
        return replace_text(markdown, pattern, replacement)

    elif op_type == "transform_traits_to_headings":
        section_heading = operation.get("section_heading")
        if not section_heading:
            raise ValueError("transform_traits_to_headings requires 'section_heading'")
        heading_level = operation.get("heading_level", 4)
        return transform_traits_to_headings(markdown, section_heading, heading_level)

    # Should never reach here due to earlier check
    raise ValueError(f"Unhandled operation type: {op_type}")
