"""Unit tests for compact delivery of link-heavy reference sections."""

from pfruleslawyer.rag.rules_lawyer import (
    LINK_TABLE_MIN_CHARS, compact_link_table, format_section_for_judge, strip_link_urls,
)


def link_table(rows: int) -> str:
    lines = ["### Table: Items", "", "Intro text about the table.", "", "| d% | Item | Price |", "| --- | --- | --- |"]
    for i in range(rows):
        lines.append(f"| {i:02} | [Item number {i}](https://www.d20pfsrd.com/magic-items/wondrous-items/a-b/item-{i}/) | {i * 10} gp |")
    return "\n".join(lines)


class TestStripLinkUrls:
    def test_keeps_link_text(self):
        assert strip_link_urls("see [grapple](https://x/y) now") == "see grapple now"

    def test_drops_bare_urls(self):
        assert strip_link_urls("source: https://example.com/a ok") == "source: ok"


class TestCompactLinkTable:
    def test_short_content_untouched(self):
        content = link_table(5)
        assert compact_link_table(content) == (content, False)

    def test_long_link_table_is_compacted_with_note(self):
        content = link_table(600)
        assert len(content) > LINK_TABLE_MIN_CHARS
        out, compacted = compact_link_table(content)
        assert compacted
        assert len(out) < len(content) / 2
        assert "Intro text about the table." in out
        assert "| 42 | Item number 42 | 420 gp |" in out
        assert "https://" not in out.split("*600 links")[0]
        assert "600 links were removed" in out

    def test_long_prose_is_left_alone(self):
        prose = "## Talents\n\n" + ("Lots of rules text with an occasional [link](https://x/y). " * 500)
        assert len(prose) > LINK_TABLE_MIN_CHARS
        out, compacted = compact_link_table(prose)
        assert not compacted and out == prose


class TestFormatSectionForJudge:
    def test_header_and_subsection(self):
        out = format_section_for_judge("Magic", "Magic Rules", "body", heading_prefix="# SOURCE 1:",
                                       best_passage_heading="Components")
        assert out.startswith("# SOURCE 1: Magic (from Magic Rules)\n*Most relevant subsection: Components*\n\nbody")

    def test_compacts_link_tables(self):
        out = format_section_for_judge("Table", "Items", link_table(600))
        assert "links were removed" in out
