"""Unit tests for lookup-mode snippet selection."""

from pfruleslawyer.search.snippets import (
    SHORT_SECTION_CHARS,
    build_snippet,
    candidate_passages,
    choose_passages,
    clean_text,
    drop_leading_heading,
    highlight_spans,
    is_link_soup,
    query_lemmas,
    select_snippets,
    select_window,
    sentence_spans,
    widen_to_paragraph,
)


def para(n: int, tag: str = "x") -> str:
    """A paragraph of roughly n characters."""
    sentence = f"This is filler sentence {tag}. "
    return (sentence * (n // len(sentence) + 1))[:n].rstrip()


def make_result(content: str, title: str = "Grapple", **extra) -> dict:
    return {"id": "x::grapple", "title": title, "description": "Grapple rules", "content": content, **extra}


class TestCleanText:
    def test_headings_lose_markers_and_anchors(self):
        text = "#### Take 5-Foot Step {#take_5-foot_step}\n\nYou can move 5 feet."
        assert clean_text(text) == "Take 5-Foot Step\n\nYou can move 5 feet."

    def test_links_unwrap_bold_and_escapes_go(self):
        text = "Provokes an [attack of opportunity](#TOC-Attacks). **Bold** and Focusing Attack\\*."
        assert clean_text(text) == "Provokes an attack of opportunity. Bold and Focusing Attack*."

    def test_blank_line_runs_collapse(self):
        assert clean_text("a\n\n\n\nb") == "a\n\nb"


class TestDropLeadingHeading:
    def test_drops_heading_naming_the_section(self):
        assert drop_leading_heading("#### Grapple {#grapple}\n\nBody.", ["Grapple"]) == "Body."

    def test_title_with_qualifier_matches_heading(self):
        text = "#### Freedom of Movement (Su)\n\nBody."
        assert drop_leading_heading(text, ["Freedom of Movement (Su) (Liberator)"]) == "Body."

    def test_heading_with_qualifier_matches_title(self):
        assert drop_leading_heading("#### Alignment Smite (Su)\n\nBody.", ["Alignment Smite"]) == "Body."

    def test_unrelated_heading_is_kept(self):
        text = "#### Special Abilities\n\nBody."
        assert drop_leading_heading(text, ["Unholy Nimbus (Su)"]) == text

    def test_no_heading_line_is_unchanged(self):
        assert drop_leading_heading("Plain first line.\nMore.", ["Grapple"]) == "Plain first line.\nMore."


class TestLinkSoup:
    def test_table_of_contents_heading(self):
        assert is_link_soup("## Magus Table of Contents\n\n+ [Spells](#spells)", "Magus Table of Contents")

    def test_mostly_links(self):
        rows = "\n".join(f"+ [Item {i}](https://example.com/items/item-{i}-very-long-url)" for i in range(10))
        assert is_link_soup(rows)

    def test_prose_with_a_link_is_not(self):
        text = "You can take a 5-foot step before, during, or after your other actions. " * 3
        assert not is_link_soup(text + "See [attack of opportunity](#aoo).")


class TestQueryTermsAndHighlights:
    def test_content_lemmas_only(self):
        lemmas = query_lemmas("Can I take a 5-foot step while grappled?")
        assert {"foot", "step", "grapple"} <= lemmas
        assert "can" not in lemmas and "take" not in lemmas and "while" not in lemmas

    def test_short_rules_terms_are_kept(self):
        assert "dc" in query_lemmas("What is the DC to cast defensively?")

    def test_highlights_match_inflections_by_lemma(self):
        text = "Grappled creatures cannot move. Taking a step of 5 feet."
        spans = highlight_spans(text, {"grapple", "foot", "step"})
        assert [text[s:e] for s, e in spans] == ["Grappled", "step", "feet"]

    def test_no_lemmas_no_spans(self):
        assert highlight_spans("anything", set()) == []


class TestSentenceWindow:
    def test_sentences_split_on_ends_and_newlines(self):
        text = "First one. Second one!\nThird line\n\nFourth (and last)."
        assert [text[s:e] for s, e in sentence_spans(text)] == [
            "First one.", "Second one!", "Third line", "Fourth (and last).",
        ]

    def test_short_text_is_whole(self):
        assert select_window("Short text.", {"text"}, max_chars=100) == (0, 11)

    def test_window_covers_the_most_query_terms(self):
        text = para(300, "a") + " Grappled creatures cannot take a 5-foot step. " + para(300, "b")
        start, end = select_window(text, {"grapple", "foot", "step"}, max_chars=120)
        assert "Grappled creatures cannot take a 5-foot step." in text[start:end]
        assert end - start <= 120

    def test_ties_go_to_the_earliest_run(self):
        text = "Grapple rules start here. " + para(200, "a") + " Later grapple mention. " + para(200, "b")
        start, _end = select_window(text, {"grapple"}, max_chars=150)
        assert start == 0

    def test_no_match_shows_the_head(self):
        text = para(400, "a")
        start, end = select_window(text, {"grapple"}, max_chars=100)
        assert start == 0 and end <= 100

    def test_overlong_single_sentence_cuts_at_a_word(self):
        text = ("word " * 100).strip()
        start, end = select_window(text, {"zzz"}, max_chars=50)
        assert start == 0 and end <= 50
        assert text[end - 1] != " " and text[end] == " "


class TestWidenToParagraph:
    def test_mid_paragraph_passage_extends_back(self):
        content = "#### Concentration\n\nLead-in sentence. The more distracting the interruption, the higher the DC."
        passage = "The more distracting the interruption, the higher the DC."
        assert widen_to_paragraph(content, passage) == "Lead-in sentence. " + passage

    def test_passage_at_paragraph_start_is_unchanged(self):
        content = "Intro.\n\nSecond paragraph here."
        assert widen_to_paragraph(content, "Second paragraph here.") == "Second paragraph here."

    def test_passage_under_heading_is_unchanged(self):
        content = "#### Pin\nBody of pin."
        assert widen_to_paragraph(content, "Body of pin.") == "Body of pin."


class TestChoosePassages:
    def test_short_section_is_not_scored(self):
        result = make_result("#### Grapple {#grapple}\n\nShort body.")
        calls = []
        choose_passages("grapple", [result], scorer=lambda pairs: calls.append(pairs) or [0.0] * len(pairs))
        assert calls == [] and "snippet_passage" not in result

    def test_best_scoring_passage_wins(self):
        content = (
            "#### Grapple {#grapple}\n\n" + para(900, "intro")
            + "\n\n##### Pin\n\n" + para(900, "pin")
            + "\n\n##### If You Are Grappled\n\n" + para(900, "held")
        )
        result = make_result(content, best_passage=None)

        def scorer(pairs):
            return [1.0 if "If You Are Grappled" in doc else 0.0 for _q, doc in pairs]

        choose_passages("step while grappled", [result], scorer=scorer)
        assert result["snippet_heading"] == "If You Are Grappled"
        assert result["snippet_passage"].startswith("##### If You Are Grappled")

    def test_scorer_sees_title_and_heading(self):
        content = "#### Grapple {#grapple}\n\n" + para(900, "a") + "\n\n##### Pin\n\n" + para(900, "b")
        result = make_result(content)
        seen = []
        choose_passages("q", [result], scorer=lambda pairs: seen.extend(pairs) or [0.0] * len(pairs))
        assert any(doc.startswith("Grapple - Pin\n") for _q, doc in seen)

    def test_results_past_the_rescore_limit_keep_the_retrieval_passage(self):
        content = "#### Grapple {#grapple}\n\n" + para(900, "a") + "\n\n##### Pin\n\n" + para(900, "b")
        passages = candidate_passages({"content": content})
        result = make_result(content, best_passage=passages[1]["text"], best_passage_heading="Pin")
        choose_passages("q", [result], scorer=lambda pairs: [0.0] * len(pairs), rescore=0)
        assert result["snippet_heading"] == "Pin"

    def test_scorer_failure_falls_back_to_retrieval_passage(self):
        content = "#### Grapple {#grapple}\n\n" + para(900, "a") + "\n\n##### Pin\n\n" + para(900, "b")
        passages = candidate_passages({"content": content})
        result = make_result(content, best_passage=passages[1]["text"], best_passage_heading="Pin")

        def broken(pairs):
            raise RuntimeError("no torch")

        choose_passages("q", [result], scorer=broken)
        assert result["snippet_heading"] == "Pin"

    def test_link_lists_are_not_candidates(self):
        toc = "## Magus Table of Contents\n\n" + "\n".join(
            f"+ [Feature {i}](https://example.com/magus/#feature_{i}_long_anchor)" for i in range(20)
        )
        content = toc + "\n\n#### Spell Combat (Ex)\n\n" + para(1000, "sc")
        headings = [p["heading"] for p in candidate_passages({"content": content})]
        assert headings == ["Spell Combat (Ex)"]


class TestBuildSnippet:
    def test_short_section_shown_whole_without_its_heading(self):
        result = make_result("#### 5-foot Step {#step}\n\nYou can move 5 feet.", title="5-foot Step")
        snippet = build_snippet(result, {"foot", "step"})
        assert snippet["whole_section"] is True
        assert snippet["text"] == "You can move 5 feet."
        assert snippet["heading"] is None
        assert snippet["truncated_start"] is False and snippet["truncated_end"] is False
        assert [snippet["text"][s:e] for s, e in snippet["highlights"]] == ["feet"]

    def test_long_section_uses_chosen_passage_and_marks_truncation(self):
        body = para(SHORT_SECTION_CHARS, "a")
        content = "#### Grapple {#grapple}\n\n" + body + "\n\n##### Pin\n\n" + para(1200, "pin")
        result = make_result(content, snippet_passage="##### Pin\n\n" + para(1200, "pin"), snippet_heading="Pin")
        snippet = build_snippet(result, set(), max_chars=200)
        assert snippet["heading"] == "Pin"
        assert snippet["whole_section"] is False
        assert not snippet["text"].startswith("Pin")
        assert len(snippet["text"]) <= 200
        assert snippet["truncated_end"] is True

    def test_section_heading_is_not_a_breadcrumb(self):
        content = "#### Grapple {#grapple}\n\n" + para(1500, "a")
        result = make_result(content, snippet_passage="#### Grapple {#grapple}\n\n" + para(1500, "a"), snippet_heading="Grapple")
        assert build_snippet(result, set())["heading"] is None

    def test_title_only_section_without_content_uses_description(self):
        result = {"id": "x", "title": "Fireball", "description": "A burst of flame.", "content": None}
        assert build_snippet(result, set())["text"] == "A burst of flame."


class TestSelectSnippets:
    def test_one_snippet_per_result_in_order(self):
        results = [
            make_result("#### A {#a}\n\nAlpha body.", title="A"),
            make_result("#### B {#b}\n\nBeta body.", title="B"),
        ]
        snippets = select_snippets("alpha", results, scorer=lambda pairs: [0.0] * len(pairs))
        assert [s["text"] for s in snippets] == ["Alpha body.", "Beta body."]
        assert [results[0]["content"][s:e] for s, e in []] == []
        assert snippets[0]["highlights"] and not snippets[1]["highlights"]
