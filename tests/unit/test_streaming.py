"""The web streaming loop at the tool-call limit.

Mirrors ``TestAnswerConversation.test_tool_limit_leaves_history_valid`` for
``stream_rules_question``: the sixth tool call is refused, the pending
``tool_use`` blocks are closed, and the judge gets one final turn without
tools instead of the stream ending in an ``error`` event.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from pfruleslawyer.rag import tool_limit_results
from pfruleslawyer.web.streaming import stream_rules_question
from tests.unit.test_conversation import FakeBlock, make_result, text_block, tool_use_block

PAGE = "https://www.d20pfsrd.com/x/"


def usage():
    return SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0)


def events_for(blocks):
    """The SDK stream events that carry these content blocks."""
    events = []
    for b in blocks:
        if b.type == "tool_use":
            events.append(SimpleNamespace(type="content_block_start",
                                          content_block=SimpleNamespace(type="tool_use", id=b.id, name=b.name)))
            events.append(SimpleNamespace(type="content_block_delta",
                                          delta=SimpleNamespace(type="input_json_delta", partial_json='{"query": "q"}')))
        else:
            events.append(SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="text")))
            events.append(SimpleNamespace(type="content_block_delta",
                                          delta=SimpleNamespace(type="text_delta", text=b.text)))
        events.append(SimpleNamespace(type="content_block_stop"))
    return events


class FakeStream:
    def __init__(self, blocks, stop_reason):
        self.blocks = blocks
        self.stop_reason = stop_reason

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        async def gen():
            for e in events_for(self.blocks):
                yield e
        return gen()

    async def get_final_message(self):
        return SimpleNamespace(content=self.blocks, stop_reason=self.stop_reason, usage=usage())


def make_client(turns):
    client = MagicMock()
    client.messages.stream.side_effect = [FakeStream(blocks, stop) for blocks, stop in turns]
    return client


async def collect(gen):
    return [e async for e in gen]


@pytest.fixture
def quiet():
    store = MagicMock()
    store.query.return_value = [make_result(f"{PAGE}::x", "X")]
    with patch("pfruleslawyer.web.streaming.get_store", return_value=store), \
         patch("pfruleslawyer.web.streaming.execute_search", return_value=("## results", set(), [])), \
         patch("sys.stderr"):
        yield


def test_tool_limit_gives_the_judge_a_final_turn_without_tools(quiet):
    turns = [([tool_use_block(f"tu_{i}", f"q{i}")], "tool_use") for i in range(6)]
    turns.append(([text_block("Best effort [S1].")], "end_turn"))
    client = make_client(turns)

    with patch("pfruleslawyer.web.streaming.anthropic.AsyncAnthropic", return_value=client):
        events = asyncio.run(collect(stream_rules_question("q", rerank=False)))

    kinds = [e["event"] for e in events]
    assert "error" not in kinds
    assert kinds[-1] == "done"
    assert "".join(e["data"]["content"] for e in events if e["event"] == "text") == "Best effort [S1]."
    # The refused turn is reported as intermediate, the answer as final
    assert [e["data"]["is_final"] for e in events if e["event"] == "turn_complete"][-2:] == [False, True]

    messages = events[-1]["data"]["conversation"]["messages"]
    assert messages[-3]["role"] == "assistant"
    assert messages[-3]["content"][0]["id"] == "tu_5"
    assert messages[-2] == {"role": "user", "content": tool_limit_results([{"id": "tu_5"}])}
    assert messages[-1] == {"role": "assistant", "content": [{"type": "text", "text": "Best effort [S1]."}]}
    # The final turn was made without tools
    assert "tools" not in client.messages.stream.call_args.kwargs
    assert client.messages.stream.call_count == 7
