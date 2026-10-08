"""Unit tests for source numbering and answer citations."""

from pfruleslawyer.rag.rules_lawyer import (
    SourceRegistry,
    cited_numbers,
    extract_citations,
    format_citations,
    format_context,
    format_followed_section,
    section_anchor,
    source_from_result,
)


def make_result(id: str, title: str, content: str | None = None, **extra) -> dict:
    page = id.rsplit("::", 1)[0]
    r = {
        "id": id,
        "title": title,
        "source_file": page,
        "source_name": "Test Source",
        "content": content if content is not None else f"## {title} {{#{id.rsplit('::', 1)[1]}}}\n\n{title} body.",
    }
    r.update(extra)
    return r


PAGE = "https://www.d20pfsrd.com/gamemastering/combat/"


class TestSourceRegistry:
    def test_numbers_continue_across_deliveries(self):
        """Initial search and later tool results share one numbering."""
        registry = SourceRegistry()
        initial = format_context([make_result(f"{PAGE}::a", "A"), make_result(f"{PAGE}::b", "B")],
                                 registry=registry)
        later = format_context([make_result(f"{PAGE}::c", "C")], registry=registry)

        assert "# SOURCE 1: A" in initial and "# SOURCE 2: B" in initial
        assert "# SOURCE 3: C" in later
        assert [s["n"] for s in registry.sources] == [1, 2, 3]

    def test_same_section_keeps_its_number(self):
        registry = SourceRegistry()
        format_context([make_result(f"{PAGE}::a", "A")], registry=registry)
        again = format_context([make_result(f"{PAGE}::a", "A")], registry=registry)

        assert "# SOURCE 1: A" in again
        assert len(registry.sources) == 1

    def test_followed_link_is_numbered_like_search_results(self):
        registry = SourceRegistry()
        format_context([make_result(f"{PAGE}::a", "A")], registry=registry)
        followed = {"id": f"{PAGE}::grapple", "title": "Grapple", "source_name": "Combat",
                    "content": "### Grapple {#grapple}\n\nGrapple body."}

        out = format_followed_section(followed, registry)

        assert out.startswith("# SOURCE 2: Grapple (from Combat)")
        assert registry.get(2)["url"] == f"{PAGE}#grapple"

    def test_without_registry_numbers_restart(self):
        """Callers that pass no registry get the old per-call numbering."""
        out = format_context([make_result(f"{PAGE}::c", "C")])
        assert "# SOURCE 1: C" in out


class TestSourceFromResult:
    def test_deep_links_to_section_anchor(self):
        src = source_from_result(make_result(f"{PAGE}::grapple", "Grapple"), 3)
        assert src["n"] == 3
        assert src["page"] == PAGE
        assert src["url"] == f"{PAGE}#grapple"
        assert src["heading"] is None

    def test_prefers_matched_subheading_anchor(self):
        content = ("## Grapple {#grapple}\n\nintro\n\n### Pinned {#pinned}\n\npinned text\n")
        r = make_result(f"{PAGE}::grapple", "Grapple", content=content, best_passage_heading="Pinned")
        src = source_from_result(r, 1)
        assert src["url"] == f"{PAGE}#pinned"
        assert src["heading"] == "Pinned"

    def test_falls_back_to_page_without_anchor(self):
        r = make_result(f"{PAGE}::grapple", "Grapple", content="Grapple body with no heading.")
        assert source_from_result(r, 1)["url"] == PAGE

    def test_follow_link_result_derives_page_from_id(self):
        r = {"id": f"{PAGE}::trip", "title": "Trip", "source_name": "Combat", "content": "### Trip {#trip}\n\nx"}
        src = source_from_result(r, 1)
        assert src["page"] == PAGE
        assert src["url"] == f"{PAGE}#trip"


class TestSectionAnchor:
    def test_closing_hashes_and_subheading(self):
        content = "## Title {#title} ##\n\n### Sub (Ex) {#sub_ex}\n"
        assert section_anchor(content) == "title"
        assert section_anchor(content, "Sub (Ex)") == "sub_ex"
        assert section_anchor(content, "Missing") == "title"
        assert section_anchor("") is None


class TestCitedNumbers:
    def test_single_and_grouped_markers(self):
        text = "Move action [S2]. Also [S1, S3] and [S4,S2] and [S5, 6]."
        assert cited_numbers(text) == [2, 1, 3, 4, 5, 6]

    def test_ignores_plain_brackets_and_links(self):
        text = "See [grappled](https://x) and [1] and [Sx] and [S]."
        assert cited_numbers(text) == []


class TestExtractCitations:
    def test_resolves_in_citation_order_and_drops_unknown(self):
        registry = SourceRegistry()
        format_context([make_result(f"{PAGE}::a", "A"), make_result(f"{PAGE}::b", "B")],
                       registry=registry)

        cited = extract_citations("B says so [S2]. A agrees [S1]. Nothing here [S9].", registry)

        assert [c["n"] for c in cited] == [2, 1]
        assert cited[0]["title"] == "B"
        assert cited[0]["url"] == f"{PAGE}#b"

    def test_format_citations_lists_links(self):
        out = format_citations([{"n": 2, "title": "B", "name": "Combat", "url": f"{PAGE}#b", "heading": "Sub"}])
        assert "[S2] B > Sub (Combat) https://www.d20pfsrd.com/gamemastering/combat/#b" in out
        assert format_citations([]) == ""
