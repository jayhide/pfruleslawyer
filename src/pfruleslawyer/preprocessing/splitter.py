"""Deterministic splitting of oversized manifest sections.

LLM chunking favours large topics, and on chapter-scale pages it produces
sections of 20k-300k characters that hold a dozen or more sub-headings. Asking
the LLM to re-chunk such pages proved unsafe: it regroups sections under new
titles whose anchors only cover their first sub-block, silently dropping the
rest.

This module splits oversized sections mechanically instead. A section over
``MAX_SECTION_CHARS`` whose heading has sub-headings is replaced by one child
per direct sub-heading (recursively), plus an overview child for any
substantial lead-in text before the first sub-heading. Children partition the
parent exactly, so no text is lost, and sections that already exist for a
sub-heading are left alone. The LLM is used only to write descriptions and
keywords for the new children.
"""

import json
import re
import sys
from pathlib import Path

import anthropic

from pfruleslawyer.extraction.extractor import extract_section_content, get_heading_level, strip_anchor_id
from .prompts import MAX_SECTION_CHARS, format_subsection_metadata_prompt

# Lead-in text shorter than this (excluding the heading line) is not worth
# its own section; the children carry the content.
MIN_LEADIN_CHARS = 300

# A child under this size is merged with a neighbouring sibling rather than
# becoming a section of its own.
MIN_CHILD_CHARS = 300

# If splitting an oversized section would create many small sections (a
# glossary, a list of tricks or items), it is left whole, like a table.
LIST_MIN_SECTIONS = 8
LIST_MEDIAN_CHARS = 800

# Per-child content sent to the LLM when generating metadata
METADATA_EXCERPT_CHARS = 4000


def _anchor_key(markdown: str, anchor_heading: str) -> str:
    """Key identifying which heading line an anchor resolves to.

    Heading text can repeat within a page (e.g. a "Conjuration" school and a
    "Conjuration" spell list), and the extractor resolves a text-only anchor
    to the first occurrence. Keys therefore use the heading's {#id} when the
    resolved line has one, so two anchors compare equal only when they
    would extract the same block.
    """
    level = get_heading_level(anchor_heading)
    text, heading_id = strip_anchor_id(anchor_heading.lstrip('#').strip())
    if heading_id is None:
        # Resolve to the first occurrence and borrow its id
        for line in markdown.split('\n'):
            line_level = get_heading_level(line)
            if line_level is None or line_level != level:
                continue
            line_text, line_id = strip_anchor_id(line.lstrip('#').strip())
            if line_text == text:
                heading_id = line_id
                break
    if heading_id:
        return f"id:{heading_id}"
    normalized = re.sub(r'\s+', ' ', text).strip()
    return f"text:{level}:{normalized}"


def _heading_title(heading_line: str) -> str:
    """Plain title text of a heading line: no #, {#id}, links, or trailing marks."""
    text, _ = strip_anchor_id(heading_line.lstrip('#').strip())
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)  # [text](url) -> text
    text = re.sub(r'[\\*:\s]+$', '', text)  # trailing footnote marks (\*), colons
    return text.strip('* ').strip()


def _direct_children(content: str) -> list[str]:
    """Return the heading lines of a section's direct sub-sections.

    Direct children are the headings at the shallowest level that appears
    below the section's own heading.
    """
    lines = content.split('\n')
    own_level = get_heading_level(lines[0]) if lines else None
    candidates: list[tuple[int, str]] = []
    for line in lines[1:]:
        level = get_heading_level(line)
        if level is not None and (own_level is None or level > own_level):
            candidates.append((level, line.rstrip()))
    if not candidates:
        return []
    shallowest = min(level for level, _ in candidates)
    return [line for level, line in candidates if level == shallowest]


def _heading_after(markdown: str, content: str) -> str | None:
    """Return the first heading line that follows ``content`` in the markdown."""
    idx = markdown.find(content)
    if idx < 0:
        return None
    rest = markdown[idx + len(content):]
    match = re.search(r'^#{1,6}\s+\S.*$', rest, flags=re.M)
    return match.group(0).rstrip() if match else None


# Class-style suffixes such as "(Vigilante)" or "(Unchained Monk)". Skill
# suffixes like "(Cha; Trained Only)" or "(Int)" do not qualify.
_CLASS_SUFFIX_RE = re.compile(r'(\s\((?:[A-Z][a-z]{3,})(?:\s[A-Z][a-z]{3,})?\))$')


def _title_suffix(parent_title: str) -> str:
    match = _CLASS_SUFFIX_RE.search(parent_title)
    return match.group(1) if match else ""


def _heading_text_counts(markdown: str) -> dict[str, int]:
    """How many times each heading text occurs on the page (any level)."""
    counts: dict[str, int] = {}
    for line in markdown.split('\n'):
        if get_heading_level(line) is not None:
            text = _heading_title(line).lower()
            counts[text] = counts.get(text, 0) + 1
    return counts


def _child_title(heading_line: str, heading_counts: dict[str, int]) -> tuple[str, bool]:
    """Title text for a child heading and whether it needs qualifying.

    A title needs its parent's name in front when the heading text repeats
    elsewhere on the page (a "Conjuration" school and a "Conjuration" spell
    list) or is a single word ("Head", "Web", "Trip"), since bare common
    words in the title index produce false title matches.
    """
    from .processor import strip_ability_type_suffix
    raw = _heading_title(heading_line)
    text = strip_ability_type_suffix(raw)
    single_word = len(re.findall(r'[A-Za-z0-9]+', text)) <= 1
    return text, heading_counts.get(raw.lower(), 0) > 1 or single_word


def _group_title(headings: list[str], parent_title: str, heading_counts: dict[str, int]) -> str:
    """Title for a (possibly merged) child section.

    Members are joined with commas, the parent prefix is applied once if any
    member needs it, and a class-style suffix on the parent ("(Vigilante)")
    is carried over.
    """
    parts = [_child_title(h, heading_counts) for h in headings]
    text = ", ".join(t for t, _ in parts)
    if any(q for _, q in parts):
        text = f"{parent_title}: {text}"
    suffix = _title_suffix(parent_title)
    if suffix and not text.endswith(suffix.strip()):
        text += suffix
    return text


def split_oversized_sections(
    markdown: str,
    sections: list[dict],
    max_chars: int = MAX_SECTION_CHARS,
) -> tuple[list[dict], list[dict]]:
    """Replace oversized sections with sections for their sub-headings.

    Args:
        markdown: Source markdown the manifest was built from
        sections: Manifest section dicts
        max_chars: Size above which a section with sub-headings is split

    Returns:
        (new_sections, new_children): the full replacement section list in
        document order, and the subset that was created here and still
        needs a description and keywords (they carry placeholder metadata
        and ``"_parent_title"`` for the metadata prompt).
    """
    from .processor import slugify

    existing_anchors = {_anchor_key(markdown, s.get("anchor_heading", "")) for s in sections}
    heading_counts = _heading_text_counts(markdown)
    existing_ids = {s.get("id") for s in sections}

    def unique_id(base: str) -> str:
        candidate = base
        n = 2
        while candidate in existing_ids:
            candidate = f"{base}_{n}"
            n += 1
        existing_ids.add(candidate)
        return candidate

    def make_child(parent_title: str, headings: list[str], end_at: str | None) -> dict:
        child = {
            "id": unique_id(slugify(_child_title(headings[0], heading_counts)[0])),
            "title": _group_title(headings, parent_title, heading_counts),
            "anchor_heading": headings[0],
            "description": "",
            "keywords": [],
            "_parent_title": parent_title,
        }
        if end_at:
            child["end_at_heading"] = end_at
        return child

    def expand(section: dict, depth: int = 0) -> list[dict]:
        content = extract_section_content(
            markdown, section["anchor_heading"], section.get("end_at_heading")
        )
        if content is None or len(content) <= max_chars or depth > 4:
            return [section]
        headings = _direct_children(content)
        if not headings:
            return [section]  # A single table or list; nothing to split at

        sizes = []
        for h in headings:
            c = extract_section_content(markdown, h)
            sizes.append(len(c) if c else 0)

        # Group children, merging tiny ones with a neighbour we also create
        groups: list[list[int]] = []  # indices into headings
        pending_forward: list[int] | None = None
        for i, h in enumerate(headings):
            if _anchor_key(markdown, h) in existing_anchors:
                groups.append([i])  # Already a section; acts as a boundary
                pending_forward = None
                continue
            tiny = sizes[i] < MIN_CHILD_CHARS
            prev_ours = groups and _anchor_key(markdown, headings[groups[-1][0]]) not in existing_anchors
            if pending_forward is not None:
                pending_forward.append(i)
                pending_forward = None
            elif tiny and prev_ours:
                groups[-1].append(i)
            elif tiny:
                groups.append([i])
                pending_forward = groups[-1]
            else:
                groups.append([i])

        new_groups = [g for g in groups if _anchor_key(markdown, headings[g[0]]) not in existing_anchors]
        group_sizes = sorted(sum(sizes[i] for i in g) for g in new_groups)
        if len(new_groups) >= LIST_MIN_SECTIONS and group_sizes[len(group_sizes) // 2] < LIST_MEDIAN_CHARS:
            return [section]  # Many small entries: a definition list, keep whole

        parent_title = section["title"]
        parent_end = section.get("end_at_heading") or _heading_after(markdown, content)
        result: list[dict] = []

        # Lead-in before the first child heading keeps the parent's identity
        lead_in = extract_section_content(markdown, section["anchor_heading"], headings[0]) or ""
        body = '\n'.join(lead_in.split('\n')[1:]).strip()
        if len(body) >= MIN_LEADIN_CHARS:
            overview = dict(section)
            overview["end_at_heading"] = headings[0]
            overview["description"] = ""
            overview["keywords"] = []
            overview["_parent_title"] = parent_title
            result.extend(expand(overview, depth + 1))

        for group in groups:
            first = headings[group[0]]
            if _anchor_key(markdown, first) in existing_anchors:
                continue
            end_at = None
            if len(group) > 1:
                last = group[-1]
                end_at = headings[last + 1] if last + 1 < len(headings) else parent_end
                if end_at is None:
                    # Cannot bound a merged group at the end of the document;
                    # fall back to separate sections
                    for i in group:
                        existing_anchors.add(_anchor_key(markdown, headings[i]))
                        child = make_child(parent_title, [headings[i]], None)
                        result.extend(expand(child, depth + 1))
                    continue
            for i in group:
                existing_anchors.add(_anchor_key(markdown, headings[i]))
            child = make_child(parent_title, [headings[i] for i in group], end_at)
            result.extend(expand(child, depth + 1))
        return result

    output: list[dict] = []
    for section in sections:
        output.extend(expand(section))
    new_children = [s for s in output if "_parent_title" in s]
    return output, new_children


def fill_child_metadata(
    client: anthropic.Anthropic | None,
    markdown: str,
    children: list[dict],
    page_title: str,
    model: str = "claude-sonnet-5-5",
    timeout: float = 300.0,
    batch_size: int = 25,
) -> None:
    """Write descriptions and keywords into newly created child sections.

    Uses the LLM when a client is given; otherwise, or on any failure, falls
    back to a plain description derived from the titles so the manifest is
    still usable.
    """
    for child in children:
        parent = child.pop("_parent_title", page_title)
        child["description"] = f"{child['title']} (part of {parent})"
        child["keywords"] = [child["title"]]
        child["_parent"] = parent

    if client is not None:
        for start in range(0, len(children), batch_size):
            batch = children[start:start + batch_size]
            items = []
            for child in batch:
                content = extract_section_content(
                    markdown, child["anchor_heading"], child.get("end_at_heading")
                ) or ""
                items.append({
                    "id": child["id"],
                    "title": child["title"],
                    "parent": child["_parent"],
                    "content": content[:METADATA_EXCERPT_CHARS],
                })
            try:
                prompt = format_subsection_metadata_prompt(page_title, items)
                message = client.messages.create(
                    model=model, max_tokens=8192, timeout=timeout,
                    messages=[{"role": "user", "content": prompt}],
                )
                from .processor import extract_json_from_response, response_text_of
                data = extract_json_from_response(response_text_of(message))
                meta = data.get("sections", {})
                for child in batch:
                    entry = meta.get(child["id"])
                    if isinstance(entry, dict):
                        if entry.get("description"):
                            child["description"] = str(entry["description"])
                        if isinstance(entry.get("keywords"), list) and entry["keywords"]:
                            child["keywords"] = [str(k) for k in entry["keywords"]]
            except Exception as e:  # noqa: BLE001 - keep going with fallback metadata
                print(f"  Warning: metadata generation failed for {len(batch)} sections: {e}", file=sys.stderr)

    for child in children:
        child.pop("_parent", None)


def split_manifest(
    manifest: dict,
    markdown: str,
    client: anthropic.Anthropic | None,
    model: str = "claude-sonnet-5-5",
    timeout: float = 300.0,
    max_chars: int = MAX_SECTION_CHARS,
    verbose: bool = False,
) -> int:
    """Split oversized sections of a manifest in place.

    Returns:
        Number of new sections created (0 means the manifest was untouched).
    """
    sections, children = split_oversized_sections(markdown, manifest.get("sections", []), max_chars)
    if not children:
        return 0
    page_title = manifest.get("source_name") or manifest.get("file", "")
    if verbose:
        split_from = sorted({c.get("_parent_title", "") for c in children})
        print(f"  Splitting {len(split_from)} oversized section(s) into {len(children)} new: {', '.join(split_from)}")
    fill_child_metadata(client, markdown, children, page_title, model=model, timeout=timeout)
    manifest["sections"] = sections
    return len(children)


def split_existing_manifests(
    config: dict,
    db,
    manifests_dir: Path,
    client: anthropic.Anthropic | None,
    modifier,
    urls: list[str] | None = None,
    category: str | None = None,
    model: str = "claude-sonnet-5-5",
    timeout: float = 300.0,
    dry_run: bool = False,
    verbose: bool = False,
) -> None:
    """Split oversized sections across the manifests already on disk.

    Manifests whose category has ``semantic_weight: 0`` (spells, feats and
    other title-lookup content delivered whole) are skipped. With
    ``dry_run`` nothing is written and no API calls are made.
    """
    from .from_db import url_to_manifest_filename

    weights = config.get("category_weights", {})
    title_only = {
        name for name, w in weights.items()
        if isinstance(w, dict) and w.get("semantic_weight", 1.0) == 0
    }

    manifest_paths = sorted(Path(manifests_dir).glob("*.json"))
    if urls:
        wanted = {url_to_manifest_filename(u) for u in urls}
        manifest_paths = [p for p in manifest_paths if p.name in wanted]

    changed = 0
    created = 0
    oversized_before = 0
    oversized_after = 0
    for path in manifest_paths:
        with open(path, encoding="utf-8") as f:
            manifest = json.load(f)
        if manifest.get("category") in title_only:
            continue
        if category and manifest.get("category") != category:
            continue
        source_path = manifest.get("source_path", "")
        if not source_path.startswith("http"):
            continue
        markdown = modifier.get_markdown(db, source_path) if modifier else db.get_markdown(source_path)
        if not markdown:
            continue

        before = [
            s for s in manifest.get("sections", [])
            if len(extract_section_content(markdown, s["anchor_heading"], s.get("end_at_heading")) or "") > MAX_SECTION_CHARS
        ]
        if not before:
            continue
        oversized_before += len(before)

        sections, children = split_oversized_sections(markdown, manifest["sections"])
        after = [
            s for s in sections
            if len(extract_section_content(markdown, s["anchor_heading"], s.get("end_at_heading")) or "") > MAX_SECTION_CHARS
        ]
        oversized_after += len(after)
        if not children:
            if verbose:
                print(f"{path.name}: {len(before)} oversized section(s) have no sub-headings to split at")
            continue

        changed += 1
        created += len(children)
        print(
            f"{path.name}: {len(manifest['sections'])} -> {len(sections)} sections "
            f"({len(children)} new, {len(after)} still over {MAX_SECTION_CHARS:,} chars)"
        )
        if verbose:
            for child in children:
                size = len(extract_section_content(markdown, child["anchor_heading"], child.get("end_at_heading")) or "")
                print(f"    + {size:7,}  {child['title']}")
        if dry_run:
            continue
        page_title = manifest.get("source_name") or manifest.get("file", "")
        fill_child_metadata(client, markdown, children, page_title, model=model, timeout=timeout)
        manifest["sections"] = sections
        with open(path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

    print(
        f"\n{'Would change' if dry_run else 'Changed'} {changed} manifest(s), "
        f"{created} new sections; oversized sections {oversized_before} -> {oversized_after}"
    )
