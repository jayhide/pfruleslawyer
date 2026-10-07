#!/usr/bin/env python3
"""
Filter scraped Pathfinder 1e spells to those that are on the Druid spell list
AND have a range of "personal" (exact match, case-insensitive).
"""

import re
import sqlite3
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = REPO_ROOT / "scraper" / "html_cache.db"
OUTPUT_TSV = Path(__file__).parent / "druid_personal_spells.tsv"

SPELL_URL_PREFIX = "https://www.d20pfsrd.com/magic/all-spells/"

LEVEL_RE = re.compile(r"\*\*Level\*\*", re.IGNORECASE)
RANGE_RE = re.compile(r"\*\*Range\*\*\s*([^\n;]+)", re.IGNORECASE)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
DRUID_RE = re.compile(r"\bdruid\s+(\d+)\b", re.IGNORECASE)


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
    cleaned = re.sub(r"\s*\{#[^}]+\}\s*$", "", cleaned).strip()
    return cleaned


def extract_level_segment(markdown: str, level_start: int) -> str:
    """Extract text after **Level** up to the next bold field marker or paragraph break."""
    after = markdown[level_start:]
    after = re.sub(r"^\*\*Level\*\*\s*", "", after, count=1, flags=re.IGNORECASE)
    end_match = re.search(r";\s*\*\*|\n\n", after)
    if end_match:
        segment = after[: end_match.start()]
    else:
        segment = after[:500]
    return strip_md_links(segment)


def find_range_after(markdown: str, pos: int) -> str | None:
    """Find the first **Range** value after pos, within the same spell block."""
    window = markdown[pos : pos + 4000]
    next_heading = re.search(r"\n#{1,6}\s", window)
    if next_heading:
        window = window[: next_heading.start()]
    m = RANGE_RE.search(window)
    if not m:
        return None
    return strip_md_links(m.group(1)).strip()


def url_to_slug(url: str) -> str:
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return slug.replace("-", " ").title()


def process_page(url: str, markdown: str) -> list[dict]:
    """Find every druid-spell-with-range-personal block on a page."""
    results = []
    for level_match in LEVEL_RE.finditer(markdown):
        segment = extract_level_segment(markdown, level_match.start())
        druid_match = DRUID_RE.search(segment)
        if not druid_match:
            continue
        druid_level = int(druid_match.group(1))

        range_value = find_range_after(markdown, level_match.end())
        if not range_value:
            continue
        if range_value.lower() != "personal":
            continue

        name = find_preceding_heading(markdown, level_match.start(), url_to_slug(url))
        results.append(
            {
                "druid_level": druid_level,
                "name": name,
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
    print(f"Found {len(all_results)} druid spells with Range personal.\n")

    header = f"{'Lvl':>3}  {'Spell':<40}  URL"
    print(header)
    print("-" * len(header))
    for r in all_results:
        print(f"{r['druid_level']:>3}  {r['name']:<40}  {r['url']}")

    OUTPUT_TSV.write_text(
        "druid_level\tspell\turl\n"
        + "\n".join(
            f"{r['druid_level']}\t{r['name']}\t{r['url']}" for r in all_results
        )
        + "\n"
    )
    print(f"\nWrote {OUTPUT_TSV.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
