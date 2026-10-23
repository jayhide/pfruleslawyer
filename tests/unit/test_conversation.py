"""Unit tests for follow-up questions (conversation continuation)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from pfruleslawyer.rag.rules_lawyer import (
    FOLLOWUP_PROMPT_TEMPLATE,
    USER_PROMPT_TEMPLATE,
    Conversation,
    SourceRegistry,
    answer_rules_question,
    content_to_dicts,
    format_context,
    start_followup,
    tool_limit_results,
)

PAGE = "https://www.d20pfsrd.com/gamemastering/combat/"


def make_result(id: str, title: str) -> dict:
    page = id.rsplit("::", 1)[0]
    return {
        "id": id,
        "title": title,
        "source_file": page,
        "source_name": "Combat",
        "content": f"## {title} {{#{id.rsplit('::', 1)[1]}}}\n\n{title} body.",
        "score": 0.9,
        "semantic_score": 0.8,
    }


class TestSourceRegistryRestore:
    def test_restored_registry_continues_numbering(self):
        first = SourceRegistry()
        format_context([make_result(f"{PAGE}::a", "A"), make_result(f"{PAGE}::b", "B")], registry=first)

        restored = SourceRegistry.from_sources(first.sources)
        later = format_context([make_result(f"{PAGE}::c", "C")], registry=restored)

        assert "# SOURCE 3: C" in later
        assert [s["n"] for s in restored.sources] == [1, 2, 3]
        assert restored.get(1)["title"] == "A"

    def test_restored_registry_keeps_numbers_of_known_sections(self):
        first = SourceRegistry()
        format_context([make_result(f"{PAGE}::a", "A")], registry=first)

        restored = SourceRegistry.from_sources(first.sources)
        again = format_context([make_result(f"{PAGE}::a", "A")], registry=restored)

        assert "# SOURCE 1: A" in again
        assert len(restored.sources) == 1

    def test_ids_cover_everything_delivered(self):
        registry = SourceRegistry()
        format_context([make_result(f"{PAGE}::a", "A"), make_result(f"{PAGE}::b", "B")], registry=registry)
        assert registry.ids == {f"{PAGE}::a", f"{PAGE}::b"}
        assert SourceRegistry.from_sources(registry.sources).ids == registry.ids

    def test_rejects_out_of_order_records(self):
        with pytest.raises(ValueError):
            SourceRegistry.from_sources([{"n": 2, "id": "x", "title": "X"}])


class TestStartFollowup:
    def test_appends_follow_up_prompt_to_history(self):
        registry = SourceRegistry()
        format_context([make_result(f"{PAGE}::a", "A")], registry=registry)
        conversation = Conversation(
            messages=[{"role": "user", "content": "q"}, {"role": "assistant", "content": [{"type": "text", "text": "a"}]}],
            sources=registry.sources,
        )

        restored, messages = start_followup(conversation, "What about flying?")

        assert messages[:2] == conversation.messages
        assert messages[2] == {"role": "user", "content": FOLLOWUP_PROMPT_TEMPLATE.format(question="What about flying?")}
        assert "What about flying?" in messages[2]["content"]
        assert restored.sources == registry.sources
        # The original conversation is not mutated
        assert len(conversation.messages) == 2

    def test_tool_limit_results_close_every_tool_use(self):
        results = tool_limit_results([{"id": "tu_1"}, SimpleNamespace(id="tu_2")])
        assert [r["tool_use_id"] for r in results] == ["tu_1", "tu_2"]
        assert all(r["type"] == "tool_result" for r in results)


# --- answer_rules_question with a fake Anthropic client -----------------------


class FakeBlock:
    def __init__(self, **fields):
        self._fields = fields
        for k, v in fields.items():
            setattr(self, k, v)

    def model_dump(self, mode="json", exclude_none=True):
        return dict(self._fields)


def text_block(text):
    return FakeBlock(type="text", text=text)


def tool_use_block(id, query):
    return FakeBlock(type="tool_use", id=id, name="search_rules", input={"query": query})


def response(blocks, stop_reason="end_turn"):
    usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    return SimpleNamespace(content=blocks, stop_reason=stop_reason, usage=usage)


def make_client(responses):
    client = MagicMock()
    client.messages.create.side_effect = list(responses)
    return client


def make_store(initial, searched=None):
    store = MagicMock()
    store.query.side_effect = [initial] + ([searched] if searched is not None else [])
    return store


@pytest.fixture
def quiet():
    with patch("pfruleslawyer.rag.rules_lawyer.print_search_results"), patch("sys.stderr"):
        yield


class TestAnswerConversation:
    def test_first_answer_returns_a_serializable_conversation(self, quiet):
        store = make_store([make_result(f"{PAGE}::grapple", "Grapple")])
        client = make_client([response([text_block("Grapple works like so [S1].")])])

        with patch("pfruleslawyer.rag.rules_lawyer.anthropic.Anthropic", return_value=client):
            answer = answer_rules_question("How does grapple work?", store=store)

        conv = answer.conversation
        assert [m["role"] for m in conv.messages] == ["user", "assistant"]
        assert conv.messages[0]["content"] == USER_PROMPT_TEMPLATE.format(
            context=format_context([make_result(f"{PAGE}::grapple", "Grapple")]),
            question="How does grapple work?",
        )
        assert conv.messages[1]["content"] == [{"type": "text", "text": "Grapple works like so [S1]."}]
        assert [s["n"] for s in conv.sources] == [1]
        assert answer.citations[0]["title"] == "Grapple"

    def test_follow_up_skips_initial_search_and_extends_history(self, quiet):
        prior_registry = SourceRegistry()
        format_context([make_result(f"{PAGE}::grapple", "Grapple")], registry=prior_registry)
        prior = Conversation(
            messages=[
                {"role": "user", "content": "initial prompt"},
                {"role": "assistant", "content": [{"type": "text", "text": "Ruling [S1]."}]},
            ],
            sources=prior_registry.sources,
        )

        # The judge searches once, then answers citing both the old and new section
        store = MagicMock()
        store.query.return_value = [make_result(f"{PAGE}::pinned", "Pinned")]
        client = make_client([
            response([text_block("Let me check pinned."), tool_use_block("tu_1", "pinned condition")], stop_reason="tool_use"),
            response([text_block("Pinned builds on grapple [S1, S2].")]),
        ])

        with patch("pfruleslawyer.rag.rules_lawyer.anthropic.Anthropic", return_value=client):
            answer = answer_rules_question("What if the target is pinned?", store=store, conversation=prior)

        # Only the tool search hit the store; there was no initial search
        assert store.query.call_count == 1
        assert store.query.call_args.args[0] == "pinned condition"

        # The follow-up prompt went after the prior history, and the API saw the whole history
        sent = client.messages.create.call_args_list[0].kwargs["messages"]
        assert sent[:2] == prior.messages
        assert sent[2]["role"] == "user" and "What if the target is pinned?" in sent[2]["content"]

        # The tool result numbered the new section after the old one. (The
        # mock holds the live messages list, so index from the front.)
        sent = client.messages.create.call_args_list[1].kwargs["messages"]
        assert sent[3]["content"][1]["id"] == "tu_1"
        tool_result = sent[4]["content"][0]
        assert tool_result["tool_use_id"] == "tu_1"
        assert "# SOURCE 2: Pinned" in tool_result["content"]

        # Citations resolve across both questions
        assert [c["n"] for c in answer.citations] == [1, 2]
        assert [c["title"] for c in answer.citations] == ["Grapple", "Pinned"]

        # The returned conversation carries everything, ending with the final answer
        conv = answer.conversation
        assert [m["role"] for m in conv.messages] == ["user", "assistant", "user", "assistant", "user", "assistant"]
        assert conv.messages[-1]["content"] == [{"type": "text", "text": "Pinned builds on grapple [S1, S2]."}]
        assert [s["n"] for s in conv.sources] == [1, 2]
        # and the caller's conversation object was not mutated
        assert len(prior.messages) == 2

    def test_tool_limit_leaves_history_valid(self, quiet):
        """A turn cut off at the tool-call limit closes its tool_use blocks."""
        store = MagicMock()
        store.query.return_value = [make_result(f"{PAGE}::x", "X")]
        # Each turn issues one search; the sixth is refused and the judge
        # gets a final turn without tools
        turns = [response([tool_use_block(f"tu_{i}", f"q{i}")], stop_reason="tool_use") for i in range(6)]
        turns.append(response([text_block("Best effort [S1].")]))
        client = make_client(turns)

        with patch("pfruleslawyer.rag.rules_lawyer.anthropic.Anthropic", return_value=client):
            answer = answer_rules_question("q", store=store)

        messages = answer.conversation.messages
        assert messages[-3]["role"] == "assistant"
        assert messages[-3]["content"][0]["id"] == "tu_5"
        assert messages[-2] == {"role": "user", "content": tool_limit_results([{"id": "tu_5"}])}
        assert messages[-1] == {"role": "assistant", "content": [{"type": "text", "text": "Best effort [S1]."}]}
        assert answer.text == "Best effort [S1]."
        assert "tools" not in client.messages.create.call_args.kwargs

    def test_content_to_dicts_uses_block_dump(self):
        assert content_to_dicts([text_block("hi")]) == [{"type": "text", "text": "hi"}]
