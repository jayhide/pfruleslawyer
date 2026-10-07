"""Extract section content from markdown files using manifest definitions."""

import json
import re
from pathlib import Path

from pfruleslawyer.core import HtmlCacheDB, Section
from pfruleslawyer.modification import MarkdownModifier


def strip_anchor_id(text: str) -> tuple[str, str | None]:
    """Strip {#anchor-id} suffix from heading text.

    Args:
        text: Heading text, possibly with {#id} suffix

    Returns:
        Tuple of (text_without_anchor, anchor_id or None)
    """
    match = re.match(r'^(.+?)\s*\{#([^}]+)\}\s*$', text)
    if match:
        return match.group(1).strip(), match.group(2)
    return text, None


def get_heading_level(line: str) -> int | None:
    """Get the heading level (1-6) from a markdown line, or None if not a heading.

    Handles both plain headings and headings with {#id} suffix.

    Args:
        line: A line of markdown text

    Returns:
        The heading level (1-6) or None if not a heading
    """
    match = re.match(r'^(#{1,6})\s+', line)
    if match:
        return len(match.group(1))
    return None


def extract_section_content(
    markdown: str,
    anchor_heading: str,
    end_at_heading: str | None = None
) -> str | None:
    """Extract content for a section starting at the anchor heading.

    Extracts all content from the anchor heading until the next heading
    at the same or higher level (fewer # symbols). If end_at_heading is
    given, the section instead runs until that heading (or a heading of
    strictly higher level than the anchor), which allows a section to span
    several sibling headings.

    Args:
        markdown: The full markdown content
        anchor_heading: The exact heading text to find (e.g., "### Initiative")
        end_at_heading: Optional heading text to stop at (for bounded sections)

    Returns:
        The section content including the heading, or None if not found
    """
    lines = markdown.split('\n')

    # Parse the anchor heading to get its level
    anchor_level = get_heading_level(anchor_heading)
    if anchor_level is None:
        return None

    # Normalize the anchor heading for comparison. A {#id} suffix, when
    # present, identifies the heading uniquely even if its text repeats.
    anchor_text, anchor_id = strip_anchor_id(anchor_heading.lstrip('#').strip())

    # Parse end_at_heading if provided
    end_at_text = None
    end_at_id = None
    end_at_level = None
    if end_at_heading:
        end_at_level = get_heading_level(end_at_heading)
        end_at_text, end_at_id = strip_anchor_id(end_at_heading.lstrip('#').strip())

    def _find_heading(text: str, heading_id: str | None, level: int | None, start: int) -> int | None:
        """Index of the first line from ``start`` matching the heading.

        Prefers an id match when the target carries an id; falls back to a
        text-and-level match (first occurrence) otherwise or if no line has
        that id.
        """
        if heading_id is not None:
            for i in range(start, len(lines)):
                line_level = get_heading_level(lines[i])
                if line_level is None:
                    continue
                _, line_id = strip_anchor_id(lines[i].lstrip('#').strip())
                if line_id == heading_id:
                    return i
        for i in range(start, len(lines)):
            line_level = get_heading_level(lines[i])
            if line_level is None:
                continue
            line_text, _ = strip_anchor_id(lines[i].lstrip('#').strip())
            if line_text == text and (level is None or line_level == level):
                return i
        return None

    # Find the start of the section
    start_idx = _find_heading(anchor_text, anchor_id, anchor_level, 0)
    if start_idx is None:
        return None

    # Find the end of the section
    end_idx = len(lines)
    end_at_idx = None
    if end_at_text:
        end_at_idx = _find_heading(end_at_text, end_at_id, end_at_level, start_idx + 1)
    for i in range(start_idx + 1, len(lines)):
        if end_at_idx is not None and i == end_at_idx:
            end_idx = i
            break
        line_level = get_heading_level(lines[i])
        if line_level is None:
            continue
        # Without an explicit end, stop at the next same-or-higher level
        # heading; with one, only a strictly higher heading cuts it short
        if line_level < anchor_level or (end_at_idx is None and line_level == anchor_level):
            end_idx = i
            break

    # Extract and return the content
    section_lines = lines[start_idx:end_idx]
    content = '\n'.join(section_lines).strip()

    return content


# Default paths relative to project root
DEFAULT_RULES_DIR = Path(__file__).parent.parent.parent.parent / "rules"
DEFAULT_MANIFESTS_DIR = Path(__file__).parent.parent.parent.parent / "data" / "manifests"


class SectionExtractor:
    """Extracts sections from markdown files using manifest definitions."""

    def __init__(
        self,
        rules_dir: str | Path | None = None,
        manifests_dir: str | Path | None = None,
        db: HtmlCacheDB | None = None,
        modifier: MarkdownModifier | None = None
    ):
        """Initialize the extractor.

        Args:
            rules_dir: Directory containing markdown rules files (legacy)
            manifests_dir: Directory containing manifest JSON files
            db: Database instance for fetching markdown from URLs
            modifier: MarkdownModifier instance for applying transformations
        """
        self.rules_dir = Path(rules_dir) if rules_dir else DEFAULT_RULES_DIR
        self.manifests_dir = Path(manifests_dir) if manifests_dir else DEFAULT_MANIFESTS_DIR
        self.db = db or HtmlCacheDB()
        self.modifier = modifier or MarkdownModifier()
        self._sections: list[Section] | None = None
        self._markdown_cache: dict[str, str] = {}

    def _load_markdown(self, source_path: str) -> str:
        """Load and cache markdown content.

        Args:
            source_path: URL or file path. URLs are fetched from the database,
                        file paths are read from the filesystem.
        """
        if source_path not in self._markdown_cache:
            # Check if source_path is a URL
            if source_path.startswith("http://") or source_path.startswith("https://"):
                # Fetch from database with modifications applied
                markdown = self.modifier.get_markdown(self.db, source_path)
                if markdown is None:
                    raise FileNotFoundError(f"No markdown found in database for URL: {source_path}")
                self._markdown_cache[source_path] = markdown
            else:
                # Legacy: read from filesystem
                filepath = Path(source_path)
                if not filepath.exists():
                    # Try relative to rules_dir parent (project root)
                    filepath = self.rules_dir.parent / source_path
                self._markdown_cache[source_path] = filepath.read_text(encoding="utf-8")
        return self._markdown_cache[source_path]

    def _load_manifest(self, manifest_path: Path) -> dict:
        """Load a manifest JSON file."""
        with open(manifest_path, encoding="utf-8") as f:
            return json.load(f)

    def load_all_sections(self) -> list[Section]:
        """Load all sections from all manifests.

        Returns:
            List of all Section objects
        """
        if self._sections is not None:
            return self._sections

        self._sections = []

        for manifest_path in sorted(self.manifests_dir.glob("**/*.json")):
            manifest = self._load_manifest(manifest_path)
            source_file = manifest["file"]
            source_path = manifest.get("source_path", f"rules/{source_file}")
            # Fallback to title-cased filename if source_name not in manifest
            source_name = manifest.get("source_name")
            if not source_name:
                source_name = source_file.replace(".md", "").replace("-", " ").title()
            # Get category for search weight customization (default to Uncategorized)
            category = manifest.get("category", "Uncategorized")
            markdown = self._load_markdown(source_path)

            # Check for TOC content (used for class documents)
            toc_content = manifest.get("toc_content", "")

            # Extract class name from source_name for TOC header (e.g., "Class: Magus" -> "Magus")
            class_name = None
            if toc_content and source_name and source_name.startswith("Class: "):
                class_name = source_name[7:]  # Strip "Class: " prefix

            for section_def in manifest["sections"]:
                # Extract content with optional end_at_heading
                end_at = section_def.get("end_at_heading")
                content = extract_section_content(
                    markdown,
                    section_def["anchor_heading"],
                    end_at_heading=end_at
                )

                if content is None:
                    print(f"Warning: Could not find section '{section_def['id']}' "
                          f"with anchor '{section_def['anchor_heading']}' in {source_path}")
                    continue

                # Prepend TOC for class documents
                if toc_content and class_name:
                    toc_header = f"## {class_name} Table of Contents\n\n{toc_content}\n\n---\n\n"
                    content = toc_header + content

                # Section-level category overrides manifest-level category
                section_category = section_def.get("category", category)

                section = Section(
                    id=section_def["id"],
                    title=section_def["title"],
                    description=section_def["description"],
                    keywords=section_def["keywords"],
                    content=content,
                    source_file=source_path,
                    source_name=source_name,
                    anchor_heading=section_def["anchor_heading"],
                    category=section_category
                )
                self._sections.append(section)

        return self._sections

    def get_section_by_id(self, section_id: str) -> Section | None:
        """Get a specific section by its ID.

        Args:
            section_id: The unique section identifier

        Returns:
            The Section or None if not found
        """
        sections = self.load_all_sections()
        for section in sections:
            if section.id == section_id:
                return section
        return None

    def search_by_keyword(self, keyword: str) -> list[Section]:
        """Find sections that have a matching keyword.

        Args:
            keyword: The keyword to search for (case-insensitive)

        Returns:
            List of matching sections
        """
        keyword = keyword.lower()
        sections = self.load_all_sections()
        return [s for s in sections if keyword in [k.lower() for k in s.keywords]]

    def search_by_text(self, query: str) -> list[Section]:
        """Find sections where the query appears in title, description, or keywords.

        Args:
            query: The text to search for (case-insensitive)

        Returns:
            List of matching sections
        """
        query = query.lower()
        sections = self.load_all_sections()
        results = []

        for section in sections:
            if (query in section.title.lower() or
                query in section.description.lower() or
                any(query in k.lower() for k in section.keywords)):
                results.append(section)

        return results

    def get_sections_for_file(self, filename: str) -> list[Section]:
        """Get all sections from a specific source file.

        Args:
            filename: The source markdown filename (e.g., "combat.md")

        Returns:
            List of sections from that file
        """
        sections = self.load_all_sections()
        return [s for s in sections if s.source_file == filename]
