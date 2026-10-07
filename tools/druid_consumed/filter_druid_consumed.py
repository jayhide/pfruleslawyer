#!/usr/bin/env python3
"""
Filter scraped Pathfinder 1e spells to those that are on the Druid spell list
AND have a consumed material component (i.e. a material component with a gp value).
"""

import re
import sqlite3
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = REPO_ROOT / "scraper" / "html_cache.db"
OUTPUT_TSV = Path(__file__).parent / "druid_consumed_spells.tsv"

SPELL_URL_PREFIX = "https://www.d20pfsrd.com/magic/all-spells/"

LEVEL_RE = re.compile(r"\*\*Level\*\*", re.IGNORECASE)
COMPONENTS_RE = re.compile(r"\*\*Components?\*\*\s*([^\n]+)", re.IGNORECASE)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
DRUID_RE = re.compile(r"\bdruid\s+(\d+)\b", re.IGNORECASE)
# Material component with a parenthetical (potentially containing nested-ish text).
# Match "M" or "M/DF" (or "DF/M") followed by "(...)".
MATERIAL_RE = re.compile(r"\bM(?:\s*/\s*DF)?\s*\(([^)]+)\)", re.IGNORECASE)
DF_MATERIAL_RE = re.compile(r"\bDF\s*/\s*M\s*\(([^)]+)\)", re.IGNORECASE)
GP_RE = re.compile(r"([\d,]+)\s*gp\b", re.IGNORECASE)
NEXT_FIELD_RE = re.compile(r"\*\*[A-Z][A-Za-z ]+\*\*")


def strip_md_links(text: str) -> str:
    """Convert [text](url) to text."""
    return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)


def find_preceding_heading(markdown: str, pos: int, fallback: str) -> str:
    """Find the nearest markdown heading before `pos`."""
    best = None
    for m in HEADING_RE.finditer(markdown):
        if m.start() > pos:
            break
        best = m.group(2).strip()
    if not best:
        return fallback
    cleaned = strip_md_links(best)
    # Strip trailing kramdown-style anchor attributes like "{#curse_terrain_lesser}".
    cleaned = re.sub(r"\s*\{#[^}]+\}\s*$", "", cleaned).strip()
    return cleaned


def extract_level_segment(markdown: str, level_start: int) -> str:
    """Extract text after **Level** up to the next bold field marker or paragraph break."""
    # Skip past "**Level**"
    after = markdown[level_start:]
    after = re.sub(r"^\*\*Level\*\*\s*", "", after, count=1, flags=re.IGNORECASE)
    # Stop at semicolon-delimited next field or newline-newline.
    # The class list ends at "; **Domain**" / "; **Elemental School**" or at end of paragraph.
    end_match = re.search(r";\s*\*\*|\n\n", after)
    if end_match:
        segment = after[: end_match.start()]
    else:
        segment = after[:500]
    return strip_md_links(segment)


def find_components_after(markdown: str, pos: int) -> str | None:
    """Find the first **Components** line after pos, within the same spell block."""
    window = markdown[pos : pos + 4000]
    # Stop at next "# " heading (new spell variant).
    next_heading = re.search(r"\n#{1,6}\s", window)
    if next_heading:
        window = window[: next_heading.start()]
    m = COMPONENTS_RE.search(window)
    if not m:
        return None
    return strip_md_links(m.group(1)).strip()


def parse_consumed_material(components_line: str) -> tuple[str, str] | None:
    """
    Return (gp_cost, material_description) if the components line contains a material
    component with a gp value; otherwise None.
    """
    m = MATERIAL_RE.search(components_line) or DF_MATERIAL_RE.search(components_line)
    if not m:
        return None
    inner = m.group(1).strip()
    gp_match = GP_RE.search(inner)
    if not gp_match:
        return None
    return f"{gp_match.group(1)} gp", inner


def url_to_slug(url: str) -> str:
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return slug.replace("-", " ").title()


def process_page(url: str, markdown: str) -> list[dict]:
    """Find every druid-spell-with-consumed-material block on a page."""
    results = []
    for level_match in LEVEL_RE.finditer(markdown):
        segment = extract_level_segment(markdown, level_match.start())
        druid_match = DRUID_RE.search(segment)
        if not druid_match:
            continue
        druid_level = int(druid_match.group(1))

        components_line = find_components_after(markdown, level_match.end())
        if not components_line:
            continue
        consumed = parse_consumed_material(components_line)
        if not consumed:
            continue
        gp_cost, material = consumed

        name = find_preceding_heading(markdown, level_match.start(), url_to_slug(url))
        results.append(
            {
                "druid_level": druid_level,
                "name": name,
                "gp_cost": gp_cost,
                "material": material,
                "url": url,
            }
        )
    return results


def main() -> None:
    if not DB_PATH.exists():
        raise SystemExit(f"Database not found: {DB_PATH}")

    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT url, markdown FROM html_cache "
            "WHERE url LIKE ? AND markdown IS NOT NULL",
            (SPELL_URL_PREFIX + "%",),
        ).fetchall()
    finally:
        conn.close()

    all_results: list[dict] = []
    for url, markdown in rows:
        all_results.extend(process_page(url, markdown))

    all_results.sort(key=lambda r: (r["druid_level"], r["name"].lower()))

    print(f"Scanned {len(rows)} spell pages.")
    print(f"Found {len(all_results)} druid spells with consumed material components.\n")

    header = f"{'Lvl':>3}  {'Spell':<40}  {'Cost':>10}  Material"
    print(header)
    print("-" * len(header))
    for r in all_results:
        material = r["material"]
        if len(material) > 70:
            material = material[:67] + "..."
        print(f"{r['druid_level']:>3}  {r['name']:<40}  {r['gp_cost']:>10}  {material}")

    OUTPUT_TSV.write_text(
        "druid_level\tspell\tgp_cost\tmaterial\turl\n"
        + "\n".join(
            f"{r['druid_level']}\t{r['name']}\t{r['gp_cost']}\t{r['material']}\t{r['url']}"
            for r in all_results
        )
        + "\n"
    )
    print(f"\nWrote {OUTPUT_TSV.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
