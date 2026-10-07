"""Unit tests for deterministic splitting of oversized manifest sections."""

from pfruleslawyer.extraction.extractor import extract_section_content
from pfruleslawyer.preprocessing.splitter import split_oversized_sections


def para(n: int, tag: str = "x") -> str:
    sentence = f"Rules text about {tag}. "
    return (sentence * (n // len(sentence) + 1))[:n].rstrip()


def chapter() -> str:
    """A page with one chapter-scale section and a few siblings."""
    return "\n\n".join([
        "# Magic {#magic}",
        "## Casting Spells {#casting}",
        para(200, "casting intro"),
        "### Choosing a Spell {#choosing}",
        para(1500, "choosing"),
        "### Concentration {#concentration}",
        para(4000, "concentration"),
        "### Spell Failure {#failure}",
        para(100, "failure"),
        "### Results {#results}",
        para(1200, "results"),
        "## Arcane Spells {#arcane}",
        para(900, "arcane"),
    ])


def sizes(markdown: str, sections: list[dict]) -> dict[str, int]:
    return {
        s["title"]: len(extract_section_content(markdown, s["anchor_heading"], s.get("end_at_heading")) or "")
        for s in sections
    }


class TestSplitting:
    def test_small_sections_untouched(self):
        md = chapter()
        sections = [{"id": "arcane", "title": "Arcane Spells", "anchor_heading": "## Arcane Spells {#arcane}",
                     "description": "d", "keywords": ["k"]}]
        out, new = split_oversized_sections(md, sections, max_chars=2000)
        assert out == sections and new == []

    def test_oversized_section_replaced_by_children_without_losing_text(self):
        md = chapter()
        sections = [{"id": "casting", "title": "Casting Spells", "anchor_heading": "## Casting Spells {#casting}",
                     "description": "d", "keywords": ["k"]}]
        out, new = split_oversized_sections(md, sections, max_chars=2000)
        titles = [s["title"] for s in out]
        assert "Casting Spells" not in titles  # lead-in too short for an overview
        assert "Choosing a Spell" in titles and "Casting Spells: Concentration, Spell Failure" in titles
        assert len(new) == len(out)
        total = sum(sizes(md, out).values())
        whole = len(extract_section_content(md, "## Casting Spells {#casting}"))
        assert total >= whole - 300  # only the short lead-in is dropped
        assert all("_parent_title" in s and s["description"] == "" for s in new)

    def test_tiny_child_merges_into_previous_sibling(self):
        md = chapter()
        sections = [{"id": "casting", "title": "Casting Spells", "anchor_heading": "## Casting Spells {#casting}",
                     "description": "d", "keywords": []}]
        out, _ = split_oversized_sections(md, sections, max_chars=2000)
        merged = next(s for s in out if s["title"].startswith("Casting Spells: Concentration"))
        assert merged["title"] == "Casting Spells: Concentration, Spell Failure"
        assert merged["end_at_heading"] == "### Results {#results}"
        content = extract_section_content(md, merged["anchor_heading"], merged["end_at_heading"])
        assert "failure" in content and "results" not in content

    def test_existing_child_sections_are_kept_not_duplicated(self):
        md = chapter()
        sections = [
            {"id": "casting", "title": "Casting Spells", "anchor_heading": "## Casting Spells {#casting}",
             "description": "d", "keywords": []},
            {"id": "conc", "title": "Concentration Check", "anchor_heading": "### Concentration {#concentration}",
             "description": "existing", "keywords": ["concentration"]},
        ]
        out, new = split_oversized_sections(md, sections, max_chars=2000)
        anchors = [s["anchor_heading"] for s in out]
        assert anchors.count("### Concentration {#concentration}") == 1
        existing = next(s for s in out if s["id"] == "conc")
        assert existing["description"] == "existing"

    def test_definition_list_stays_whole(self):
        entries = "\n\n".join(f"### Trick {i} {{#trick{i}}}\n\n{para(400, f'trick {i}')}" for i in range(12))
        md = f"# Skill\n\n## Tricks {{#tricks}}\n\n{para(200)}\n\n{entries}"
        sections = [{"id": "tricks", "title": "Tricks", "anchor_heading": "## Tricks {#tricks}",
                     "description": "d", "keywords": []}]
        out, new = split_oversized_sections(md, sections, max_chars=2000)
        assert out == sections and new == []

    def test_duplicate_heading_text_resolved_by_id(self):
        md = "\n\n".join([
            "# Page",
            "## Schools {#schools}",
            "### Conjuration {#conjuration}",
            para(500, "school"),
            "## Lists {#lists}",
            para(100, "lists intro"),
            "### Conjuration {#conjuration-2}",
            para(1500, "list a"),
            "### Evocation {#evocation-2}",
            para(1500, "list b"),
        ])
        sections = [
            {"id": "conj", "title": "Conjuration School", "anchor_heading": "### Conjuration",
             "description": "d", "keywords": []},
            {"id": "lists", "title": "Spell Lists", "anchor_heading": "## Lists {#lists}",
             "description": "d", "keywords": []},
        ]
        out, new = split_oversized_sections(md, sections, max_chars=2000)
        titles = {s["title"] for s in new}
        assert "Spell Lists: Conjuration" in titles  # created, not mistaken for the school
        content = extract_section_content(md, "### Conjuration {#conjuration-2}")
        assert "list a" in content and "school" not in content


class TestExtractorEndHeading:
    def test_end_heading_spans_sibling_headings(self):
        md = chapter()
        content = extract_section_content(md, "### Choosing a Spell {#choosing}", "### Spell Failure {#failure}")
        assert "choosing" in content and "concentration" in content and "failure" not in content

    def test_without_end_heading_stops_at_sibling(self):
        md = chapter()
        content = extract_section_content(md, "### Choosing a Spell {#choosing}")
        assert "concentration" not in content
