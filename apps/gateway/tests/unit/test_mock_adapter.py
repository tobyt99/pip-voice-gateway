from pip_gateway.adapters.base import Blocked, Completed, Failed, Running, Submitted, TextDelta, UserMessage
from pip_gateway.adapters.mock import MockAdapter


async def collect(adapter, text="hello there"):
    return [e async for e in adapter.respond("thread", UserMessage(text=text, request_id="r1"))]


async def test_streaming_reply_joins_back_to_the_full_text():
    adapter = MockAdapter(replies={"hello there": "Hello Toby, this is a streamed reply."})
    events = await collect(adapter)
    assert isinstance(events[0], Submitted)
    assert isinstance(events[1], Running)
    deltas = [e for e in events if isinstance(e, TextDelta)]
    assert "".join(d.text for d in deltas) == "Hello Toby, this is a streamed reply."
    assert all(d.source == "stream" for d in deltas)
    assert isinstance(events[-1], Completed) and events[-1].streamed


async def test_non_streaming_reply_arrives_once_as_final():
    adapter = MockAdapter(streaming=False)
    events = await collect(adapter, "What's the time?")
    deltas = [e for e in events if isinstance(e, TextDelta)]
    assert len(deltas) == 1 and deltas[0].source == "final"
    assert "What's the time?" in deltas[0].text
    assert events[-1] == Completed(streamed=False, delta_count=0, tool_steps=0, char_count=len(deltas[0].text))


async def test_pending_approval_blocks_without_sending():
    adapter = MockAdapter(approval_pending=True)
    events = await collect(adapter, "yes")
    assert len(events) == 1 and isinstance(events[0], Blocked)
    assert adapter.sent == []


async def test_failure_is_terminal_and_not_retryable():
    events = await collect(MockAdapter(fail_with="nod_unavailable"))
    assert len(events) == 1 and isinstance(events[0], Failed) and not events[0].retryable


async def test_cancel_is_not_offered():
    adapter = MockAdapter()
    assert adapter.capabilities.cancellation is False
    assert await adapter.cancel("r1") is False
