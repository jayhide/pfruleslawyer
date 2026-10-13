"""Unit tests for the extractive (Haiku quote) snippet tier."""

import json
from types import SimpleNamespace

from pfruleslawyer.rag.lookup import extract_for_primary, lookup_rules
from pfruleslawyer.search.extractive import (
    EXTRACT_MODEL,
    extract_quotes,
    format_passages,
    locate_quote,
    parse_quotes,
)
from pfruleslawyer.search.snippets import apply_quotes, build_snippet

SOURCE = (
    "Casting a spell while on the defensive does not provoke an attack of opportunity. "
    "It does, however, require a concentration check (DC 15 + double the spell’s level) "
    "to successfully cast the spell. Failure means that you lose the spell."
)


class FakeClient:
    """Stands in for anthropic.Anthropic: returns a canned reply and records the request."""

    def __init__(self, reply, stop_reason="end_turn", error=None):
        self.reply = reply if isinstance(reply, str) else json.dumps(reply)
        self.stop_reason = stop_reason
        self.error = error
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.reply)],
            stop_reason=self.stop_reason,
            usage=SimpleNamespace(input_tokens=400, output_tokens=60),
        )


class TestLocateQuote:
    def test_exact_substring(self):
        assert locate_quote("Failure means that you lose the spell.", SOURCE) == (SOURCE.index("Failure"), len(SOURCE))

    def test_whitespace_and_curly_quotes_may_differ(self):
        quote = "require a concentration check (DC 15 + double the spell's  level)"
        span = locate_quote(quote, SOURCE)
        assert span is not None
        assert SOURCE[span[0]:span[1]] == "require a concentration check (DC 15 + double the spell’s level)"

    def test_paraphrase_is_rejected(self):
        assert locate_quote("Casting defensively needs a DC 15 + 2x level check.", SOURCE) is None

    def test_empty_and_overlong_are_rejected(self):
        assert locate_quote("", SOURCE) is None
        assert locate_quote("x" * 601, "x" * 700) is None


class TestParseQuotes:
    def test_quote_objects_with_keys(self):
        reply = '{"1": [{"quote": "a b c", "key": "b"}], "2": []}'
        assert parse_quotes(reply, 2) == [[("a b c", "b")], []]

    def test_plain_strings_still_parse_without_keys(self):
        assert parse_quotes('{"1": ["a"], "2": []}', 2) == [[("a", None)], []]

    def test_prose_around_json_and_missing_keys(self):
        assert parse_quotes('Here you go:\n{"2": "single"}\nDone.', 3) == [[], [("single", None)], []]

    def test_blank_key_is_none(self):
        assert parse_quotes('{"1": [{"quote": "a", "key": "  "}]}', 1) == [[("a", None)]]

    def test_at_most_two_quotes(self):
        assert parse_quotes('{"1": ["a", "b", "c"]}', 1) == [[("a", None), ("b", None)]]

    def test_no_json_raises(self):
        try:
            parse_quotes("nothing here", 1)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")


class TestExtractQuotes:
    def test_verified_spans_per_passage(self):
        client = FakeClient({"1": ["Failure means that you lose the spell."], "2": ["not in the text"]})
        extraction = extract_quotes("DC to cast defensively?", [("Cast", SOURCE), ("Other", "Some other rule.")], client=client)
        assert extraction.spans[0] == [(SOURCE.index("Failure"), len(SOURCE))]
        assert extraction.keys[0] == [None]
        assert extraction.spans[1] == []  # non-verbatim quote dropped
        assert extraction.failed is False
        assert extraction.input_tokens == 400 and extraction.cost_usd > 0

    def test_key_phrase_is_located_inside_its_quote(self):
        quote = "It does, however, require a concentration check (DC 15 + double the spell’s level) to successfully cast the spell."
        client = FakeClient({"1": [{"quote": quote, "key": "DC 15 + double the spell's level"}]})
        extraction = extract_quotes("q", [("Cast", SOURCE)], client=client)
        (ks, ke), = extraction.keys[0]
        assert SOURCE[ks:ke] == "DC 15 + double the spell’s level"
        (qs, qe), = extraction.spans[0]
        assert qs <= ks < ke <= qe

    def test_key_not_in_quote_is_dropped_but_quote_kept(self):
        quote = "Failure means that you lose the spell."
        client = FakeClient({"1": [{"quote": quote, "key": "attack of opportunity"}]})  # elsewhere in SOURCE, not in the quote
        extraction = extract_quotes("q", [("Cast", SOURCE)], client=client)
        assert extraction.spans[0] == [(SOURCE.index("Failure"), len(SOURCE))]
        assert extraction.keys[0] == [None]

    def test_request_shape(self):
        client = FakeClient({"1": []})
        extract_quotes("q", [("Label", SOURCE)], client=client)
        request = client.requests[0]
        assert request["model"] == EXTRACT_MODEL
        assert "[Passage 1] Label" in request["messages"][0]["content"]
        assert request["extra_body"] == {"output_config": {"effort": "low"}}

    def test_api_error_fails_closed(self):
        client = FakeClient({"1": []}, error=RuntimeError("boom"))
        extraction = extract_quotes("q", [("Label", SOURCE)], client=client)
        assert extraction.failed is True and extraction.spans == [[]]

    def test_refusal_fails_closed(self):
        client = FakeClient({"1": ["Failure means that you lose the spell."]}, stop_reason="refusal")
        assert extract_quotes("q", [("Label", SOURCE)], client=client).failed is True

    def test_overlapping_quotes_keep_the_first(self):
        client = FakeClient({"1": ["Failure means that you lose the spell.", "you lose the spell."]})
        extraction = extract_quotes("q", [("Label", SOURCE)], client=client)
        assert len(extraction.spans[0]) == 1

    def test_no_passages_no_call(self):
        client = FakeClient({})
        assert extract_quotes("q", [], client=client).spans == [] and client.requests == []

    def test_long_passages_are_cut(self):
        text = format_passages([("L", "x" * 5000)])
        assert len(text) < 2200


class TestApplyQuotes:
    def test_quotes_replace_text_and_mark_truncation(self):
        snippet = build_snippet({"id": "x", "title": "Cast", "content": "#### Cast {#c}\n\n" + SOURCE}, {"dc"})
        quoted = apply_quotes(snippet, [(SOURCE.index("It does"), SOURCE.index(" Failure"))], {"dc", "spell"})
        assert quoted["extracted"] is True
        assert quoted["text"].startswith("It does, however")
        assert quoted["truncated_start"] is True and quoted["truncated_end"] is True
        assert quoted["whole_section"] is False
        assert [quoted["text"][s:e] for s, e in quoted["highlights"]] == ["DC", "spell", "spell"]

    def test_two_quotes_are_joined(self):
        snippet = {"text": "", "heading": None, "whole_section": True, "truncated_start": False,
                   "truncated_end": False, "highlights": [], "extracted": False, "source_text": SOURCE}
        a, b = (0, SOURCE.index(" It does")), (SOURCE.index("Failure"), len(SOURCE))
        quoted = apply_quotes(snippet, [a, b], set())
        assert quoted["text"] == SOURCE[a[0]:a[1]] + " … " + SOURCE[b[0]:b[1]]
        assert quoted["truncated_start"] is False and quoted["truncated_end"] is False
        assert quoted["highlight_kind"] == "terms"

    def test_key_phrases_become_answer_highlights_across_joined_quotes(self):
        snippet = {"text": "", "heading": None, "whole_section": True, "truncated_start": False,
                   "truncated_end": False, "highlights": [], "extracted": False, "source_text": SOURCE}
        a = (SOURCE.index(" It does"), SOURCE.index(" Failure"))  # leading space: tests the strip offset
        b = (SOURCE.index("Failure"), len(SOURCE))
        key_a = (SOURCE.index("DC 15"), SOURCE.index(")"))
        key_b = (SOURCE.index("lose the spell"), len(SOURCE) - 1)
        quoted = apply_quotes(snippet, [a, b], {"spell"}, keys=[key_a, key_b])
        assert quoted["highlight_kind"] == "answer"
        assert [quoted["text"][s:e] for s, e in quoted["highlights"]] == ["DC 15 + double the spell’s level", "lose the spell"]

    def test_quote_without_key_falls_back_to_term_highlights(self):
        snippet = {"text": "", "heading": None, "whole_section": True, "truncated_start": False,
                   "truncated_end": False, "highlights": [], "extracted": False, "source_text": SOURCE}
        quoted = apply_quotes(snippet, [(0, len(SOURCE))], {"spell"}, keys=[None])
        assert quoted["highlight_kind"] == "terms" and quoted["highlights"]

    def test_no_spans_leaves_snippet_alone(self):
        snippet = {"text": "kept", "source_text": SOURCE, "extracted": False}
        assert apply_quotes(snippet, [], set()) is snippet


class FakeStore:
    def __init__(self, results):
        self.results = results

    def query(self, question, **kwargs):
        return [dict(r) for r in self.results]


def make_result(title, anchor, body, score):
    page = "https://www.d20pfsrd.com/gamemastering/combat/"
    return {"id": f"{page}::{anchor}", "title": title, "description": "", "source_file": page,
            "source_name": "Combat Rules", "category": "Core Rules",
            "content": f"#### {title} {{#{anchor}}}\n\n{body}", "score": score, "combined_score": score}


class TestLookupExtractive:
    def test_only_primary_results_are_sent_and_quoted(self):
        quote = "Failure means that you lose the spell."
        client = FakeClient({"1": [quote]})
        store = FakeStore([
            make_result("Cast a Spell", "cast", SOURCE, 1.0),
            make_result("Move Action", "move", "A move action lets you move.", 0.2),
        ])
        records = lookup_rules("DC to cast defensively", store=store, scorer=lambda p: [0.0] * len(p),
                               extractive=True, client=client)
        assert len(client.requests) == 1
        assert "Move Action" not in client.requests[0]["messages"][0]["content"]
        assert records[0]["snippet"]["extracted"] is True
        assert records[0]["snippet"]["text"] == quote
        assert records[0]["snippet"]["highlight_kind"] == "terms"
        assert records[1]["snippet"]["extracted"] is False
        assert "source_text" not in records[0]["snippet"]

    def test_key_phrase_reaches_the_record(self):
        client = FakeClient({"1": [{"quote": "Failure means that you lose the spell.", "key": "lose the spell"}]})
        store = FakeStore([make_result("Cast a Spell", "cast", SOURCE, 1.0)])
        records = lookup_rules("q", store=store, scorer=lambda p: [0.0] * len(p), extractive=True, client=client)
        snippet = records[0]["snippet"]
        assert snippet["highlight_kind"] == "answer"
        assert [snippet["text"][s:e] for s, e in snippet["highlights"]] == ["lose the spell"]

    def test_failed_extraction_keeps_heuristic_snippets(self):
        client = FakeClient({}, error=RuntimeError("down"))
        store = FakeStore([make_result("Cast a Spell", "cast", SOURCE, 1.0)])
        records = lookup_rules("q", store=store, scorer=lambda p: [0.0] * len(p), extractive=True, client=client)
        assert records[0]["snippet"]["extracted"] is False
        assert records[0]["snippet"]["text"] == SOURCE

    def test_section_that_fits_is_sent_whole(self):
        body = ("Intro sentence about nothing. " * 10) + "\n\n##### Pin\n\n" + ("Pin body text. " * 60)
        results = [make_result("Grapple", "grapple", body, 1.0)]
        snippets = [{"text": "Pin body text.", "heading": "Pin", "whole_section": False, "truncated_start": False,
                     "truncated_end": True, "highlights": [], "extracted": False, "source_text": "Pin body text. " * 60}]
        client = FakeClient({"1": ["Intro sentence about nothing."]})
        extract_for_primary("q", results, snippets, [True], client=client)
        sent = client.requests[0]["messages"][0]["content"]
        assert "[Passage 1] Grapple\n" in sent and "Intro sentence" in sent
        assert snippets[0]["extracted"] is True
        assert snippets[0]["heading"] is None
