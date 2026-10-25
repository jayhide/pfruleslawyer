"""Unit tests for cite mode (`rag.cite`): the judge's research returned as verified quotations."""

import json
from unittest.mock import MagicMock, patch

import pytest

from pfruleslawyer.rag.cite import (
    CITE_PROMPT_TEMPLATE,
    CITE_SYSTEM_PROMPT,
    cite_rules,
    display_text,
    format_cite,
    locate_key,
    mark_key,
    parse_citations,
    section_blocks,
    verify_quote,
)
from tests.unit.test_conversation import make_client, response, text_block, tool_use_block

PAGE = "https://www.d20pfsrd.com/gamemastering/combat/"

GRAPPLE = (
    "#### Grapple {#grapple}\n\n"
    "As a standard action, you can attempt to [grapple](https://www.d20pfsrd.com/c/#grappled) a foe.\n\n"
    "##### If You Are Grappled {#grappled}\n\n"
    "You can take any action that doesn’t require two hands to perform, such as cast a spell. "
    "Spells with *somatic* components still work.\n\n"
    "##### Pin {#pin}\n\n"
    "You can give your opponent the **pinned** condition."
)


def make_result(id, title, content, page=PAGE):
    return {"id": id, "title": title, "source_file": page, "source_name": "Combat Rules",
            "content": content, "score": 0.9, "semantic_score": 0.8}


@pytest.fixture
def quiet():
    with patch("pfruleslawyer.rag.rules_lawyer.print_search_results"), patch("sys.stderr"):
        yield


class TestParseCitations:
    def test_last_citations_object_wins_over_reasoning(self):
        text = ('First I thought {"citations": [{"source": 1, "quote": "old", "about": "x"}]} but no.\n'
                'Final:\n```json\n{"citations": [{"source": 2, "quote": "new", "about": "  y "}]}\n```')
        assert parse_citations(text) == [{"source": 2, "quote": "new", "key": None, "about": "y"}]

    def test_fields_are_coerced_and_junk_skipped(self):
        text = json.dumps({"citations": [
            {"source": "3", "quote": " q ", "about": "", "key": " "},
            "not an object",
            {"source": "many", "quote": "q"},
            {"source": 0, "quote": "", "about": "no rule found for: pets"},
        ]})
        assert parse_citations(text) == [
            {"source": 3, "quote": "q", "key": None, "about": None},
            {"source": 0, "quote": "", "key": None, "about": "no rule found for: pets"},
        ]

    def test_literal_newline_inside_a_quote_is_accepted(self):
        text = '{"citations": [{"source": 1, "quote": "line one\nline two", "about": "x"}]}'
        assert parse_citations(text)[0]["quote"] == "line one\nline two"

    def test_no_object_is_none(self):
        assert parse_citations("I could not find anything.") is None
        assert parse_citations('{"citations": "nope"}') is None


class TestSectionBlocks:
    def test_own_heading_is_not_a_subheading(self):
        blocks = section_blocks(GRAPPLE)
        assert [h for h, _ in blocks] == [None, "If You Are Grappled", "Pin"]
        assert blocks[0][1] == "As a standard action, you can attempt to grapple a foe."

    def test_text_without_headings_and_lead_in_text(self):
        assert section_blocks("Just text.") == [(None, "Just text.")]
        blocks = section_blocks("Lead-in.\n\n### Sub {#s}\n\nBody.")
        assert blocks == [(None, "Lead-in."), ("Sub", "Body.")]


class TestVerifyQuote:
    def test_verbatim_quote_with_its_subheading(self):
        found = verify_quote("You can give your opponent the pinned condition.", GRAPPLE, title="Grapple")
        assert found == {"text": "You can give your opponent the pinned condition.", "heading": "Pin"}

    def test_markdown_in_the_quote_is_tolerated(self):
        found = verify_quote("Spells with *somatic* components still work.", GRAPPLE)
        assert found["text"] == "Spells with somatic components still work."
        found = verify_quote("attempt to [grapple](https://x) a foe", GRAPPLE)
        assert found["text"] == "attempt to grapple a foe" and found["heading"] is None

    def test_ellipsis_splits_into_verified_pieces(self):
        found = verify_quote("any action that doesn't require two hands ... such as cast a spell.", GRAPPLE)
        assert found["text"] == "any action that doesn’t require two hands … such as cast a spell."
        assert found["heading"] == "If You Are Grappled"

    def test_paraphrase_and_partial_failure_are_rejected(self):
        assert verify_quote("You may take one-handed actions.", GRAPPLE) is None
        assert verify_quote("such as cast a spell ... and fly away", GRAPPLE) is None
        assert verify_quote("", GRAPPLE) is None

    def test_display_text_strips_italics_only(self):
        assert display_text("cast *solid fog* at 2*3 paces") == "cast solid fog at 2*3 paces"


class TestKeyPhrase:
    TEXT = "You can take any action that doesn’t require two hands to perform, such as cast a spell."

    def test_key_is_located_inside_the_quote(self):
        assert locate_key("doesn't require two  hands", self.TEXT) == [29, 54]
        assert locate_key("*cast a spell*", self.TEXT) == [75, 87]

    def test_key_must_be_verbatim_and_shorter_than_the_quote(self):
        assert locate_key("requires two hands", self.TEXT) is None
        assert locate_key(self.TEXT, self.TEXT) is None
        assert locate_key(None, self.TEXT) is None
        assert locate_key("", self.TEXT) is None

    def test_mark_key_wraps_the_span(self):
        assert mark_key("a b c", [2, 3]) == "a **b** c"
        assert mark_key("a b c", [2, 3], "<b>", "</b>") == "a <b>b</b> c"
        assert mark_key("a b c", None) == "a b c"
        assert mark_key("a b c", [4, 9]) == "a b c"


def run_cite(store, replies, question="Can I cast while grappled?", **kwargs):
    client = make_client(replies)
    with patch("pfruleslawyer.rag.rules_lawyer.anthropic.Anthropic", return_value=client):
        result = cite_rules(question, store=store, **kwargs)
    return result, client


class TestCiteRules:
    def test_quotes_are_verified_grouped_and_deep_linked(self, quiet):
        store = MagicMock()
        store.query.return_value = [make_result(f"{PAGE}::grapple", "Grapple", GRAPPLE)]
        reply = json.dumps({"citations": [
            {"source": 1, "quote": "You can give your opponent the pinned condition.", "about": "pinning",
             "key": "the **pinned** condition"},
            {"source": 1, "quote": "You can take any action that requires two hands.", "about": "paraphrased"},
            {"source": 1, "quote": "such as cast a spell.", "about": "casting"},
            {"source": 7, "quote": "never delivered", "about": "x"},
            {"source": 0, "quote": "", "about": "no rule found for: pets"},
        ]})
        result, client = run_cite(store, [response([text_block("Reasoning...\n" + reply)])])

        assert client.messages.create.call_args.kwargs["system"] == CITE_SYSTEM_PROMPT
        assert client.messages.create.call_args.kwargs["messages"][0]["content"].startswith(
            CITE_PROMPT_TEMPLATE.split("{context}")[0])
        assert result.unparsed is False
        assert result.dropped == 2
        assert result.missing == ["no rule found for: pets"]
        assert len(result.citations) == 1
        record = result.citations[0]
        assert record["n"] == 1 and record["title"] == "Grapple"
        assert [q["about"] for q in record["quotes"]] == ["pinning", "casting"]
        assert [q["key"] for q in record["quotes"]] == [[27, 47], None]
        assert record["quotes"][0]["url"] == f"{PAGE}#pin"
        assert record["quotes"][1]["url"] == f"{PAGE}#grappled"
        # The record links where its first quote sits
        assert record["url"] == f"{PAGE}#pin" and record["heading"] == "Pin"
        assert result.conversation is not None and result.sources[0]["n"] == 1

    def test_duplicate_quotes_are_skipped_and_headings_are_not_body_text(self, quiet):
        store = MagicMock()
        store.query.return_value = [make_result(f"{PAGE}::grapple", "Grapple", GRAPPLE)]
        reply = json.dumps({"citations": [
            {"source": 1, "quote": "such as cast a spell.", "about": "a"},
            {"source": 1, "quote": "such  as cast a spell.", "about": "same text again"},
            {"source": 1, "quote": "Pin", "about": "heading only"},
            {"source": 1, "quote": "You can give your opponent the pinned condition.", "about": "b"},
        ]})
        result, _ = run_cite(store, [response([text_block(reply)])])
        assert [q["about"] for q in result.citations[0]["quotes"]] == ["a", "b"]
        assert result.dropped == 1  # "Pin" is a heading, not rules text

    def test_missing_json_gets_one_repair_turn(self, quiet):
        store = MagicMock()
        store.query.return_value = [make_result(f"{PAGE}::grapple", "Grapple", GRAPPLE)]
        reply = json.dumps({"citations": [{"source": 1, "quote": "such as cast a spell.", "about": "casting"}]})
        result, client = run_cite(store, [
            response([text_block("I reasoned at length and forgot the JSON.")]),
            response([text_block(reply)]),
        ])
        assert result.unparsed is False
        assert result.citations[0]["quotes"][0]["text"] == "such as cast a spell."
        repair_call = client.messages.create.call_args_list[1].kwargs
        assert "tools" not in repair_call
        content = [m for m in repair_call["messages"] if m["role"] == "user"][-1]["content"]
        content = content if isinstance(content, str) else content[0]["text"]
        assert content.startswith("Your last message contained no")
        # The first turn's section text is used for verification; nothing was re-fetched
        store.section_content.assert_not_called()

    def test_sections_found_by_search_can_be_quoted(self, quiet):
        store = MagicMock()
        pinned = make_result(f"{PAGE}::pinned", "Pinned", "## Pinned {#pinned}\n\nA pinned creature cannot move.",
                             page="https://www.d20pfsrd.com/gamemastering/conditions/")
        store.query.side_effect = [[make_result(f"{PAGE}::grapple", "Grapple", GRAPPLE)], [pinned]]
        reply = json.dumps({"citations": [{"source": 2, "quote": "A pinned creature cannot move.", "about": "pinned"}]})
        result, _ = run_cite(store, [
            response([tool_use_block("tu_1", "pinned condition")], stop_reason="tool_use"),
            response([text_block(reply)]),
        ])
        assert [c["n"] for c in result.citations] == [2]
        assert result.citations[0]["quotes"][0]["text"] == "A pinned creature cannot move."
        assert result.citations[0]["url"] == "https://www.d20pfsrd.com/gamemastering/conditions/#pinned"

    def test_followup_fetches_text_for_restored_sections(self, quiet):
        store = MagicMock()
        store.query.return_value = [make_result(f"{PAGE}::grapple", "Grapple", GRAPPLE)]
        first, _ = run_cite(store, [response([text_block('{"citations": []}')])])

        # The restored registry has no section text; it comes from the store
        store.section_content.return_value = GRAPPLE
        reply = json.dumps({"citations": [{"source": 1, "quote": "You can give your opponent the pinned condition.", "about": "pin"}]})
        result, client = run_cite(store, [response([text_block(reply)])], question="What about pinning?",
                                  conversation=first.conversation)
        store.section_content.assert_called_once_with(f"{PAGE}::grapple")
        assert result.citations[0]["quotes"][0]["heading"] == "Pin"
        assert "Follow-up Question" in client.messages.create.call_args.kwargs["messages"][-2]["content"]

    def test_no_json_is_reported_not_raised(self, quiet):
        store = MagicMock()
        store.query.return_value = [make_result(f"{PAGE}::grapple", "Grapple", GRAPPLE)]
        result, _ = run_cite(store, [response([text_block("I found nothing relevant.")]),
                                     response([text_block("Still nothing.")])])
        assert result.unparsed is True and result.citations == []
        assert result.raw == "Still nothing."
        assert "Still nothing." in format_cite(result, color=False)


class TestFormatCite:
    def test_renders_quotes_labels_links_and_notes(self):
        store = MagicMock()
        store.query.return_value = [make_result(f"{PAGE}::grapple", "Grapple", GRAPPLE)]
        reply = json.dumps({"citations": [
            {"source": 1, "quote": "You can give your opponent the pinned condition.", "about": "pinning",
             "key": "pinned condition"},
            {"source": 1, "quote": "not in the text", "about": "x"},
            {"source": 0, "quote": "", "about": "no rule found for: pets"},
        ]})
        with patch("pfruleslawyer.rag.rules_lawyer.print_search_results"), patch("sys.stderr"):
            result, _ = run_cite(store, [response([text_block(reply)])])
        text = format_cite(result, color=False)
        assert "[S1] Grapple (Combat Rules)" in text
        assert "   pinning › Pin\n   > You can give your opponent the **pinned condition**.\n" in text
        assert f"{PAGE}#pin" in text
        assert "Not found: no rule found for: pets" in text
        assert "(1 quote(s) dropped as not verbatim)" in text
