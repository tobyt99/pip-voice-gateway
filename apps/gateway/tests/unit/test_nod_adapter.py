"""Contract tests for the Nod adapter against the payload shapes observed in
Phase 0 (spikes/nod-probe/pong-capture-2026-12-11.json, Nod eb59bce contracts.ts).
No real Nod is contacted.
"""

import asyncio
import json

import httpx
import pytest

from pip_gateway.adapters.base import Blocked, Completed, Deferred, Failed, FollowUp, Running, Submitted, TextDelta, UserMessage
from pip_gateway.adapters.nod import (
    APPROVAL_PENDING_NOTICE,
    NAMED_APPROVAL_NOTICE,
    APPROVAL_REQUESTED_NOTICE,
    DISPLAY_MARKER,
    TIMEOUT_NOTICE,
    VOICE_INSTRUCTION,
    NodAdapter,
    parse_sse_line,
)

THREAD = "11111111-1111-4111-8111-111111111111"
TURN = "235e0d3e-a12c-4a3e-a20f-79461e9abf0c"
OTHER_TURN = "99999999-9999-4999-8999-999999999999"
MSG = "8279a670-1d10-4472-9753-b75a46b9c40b"
T0 = "2026-12-11T18:05:37.700Z"


def user_msg(turn=TURN):
    return {"id": MSG, "role": "user", "text": "x", "turnId": turn, "streamId": None, "createdAt": T0}


def assistant(id_, text, turn=TURN, stream=None, created="2026-12-11T18:05:48.470Z", **extra):
    return {"id": id_, "role": "assistant", "text": text, "turnId": turn, "streamId": stream,
            "createdAt": created, **extra}


def state(messages=(), turns=()):
    return {"threadId": THREAD, "messages": list(messages), "turns": list(turns)}


def turn(status, id_=TURN):
    return {"id": id_, "status": status, "source": "user", "createdAt": T0}


class FakeNod:
    """Serves a scripted sequence of /api/state snapshots; records POSTs."""

    def __init__(self, states, post_statuses=(200,)):
        self.states = list(states)
        self.post_statuses = list(post_statuses)
        self.posts: list[dict] = []
        self.headers: list[httpx.Headers] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.headers.append(request.headers)
        if request.url.path == "/api/state":
            snapshot = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return httpx.Response(200, json=snapshot)
        if request.url.path == "/api/messages":
            self.posts.append(json.loads(request.content))
            status = self.post_statuses.pop(0) if len(self.post_statuses) > 1 else self.post_statuses[0]
            if status != 200:
                return httpx.Response(status, json={"error": "boom"})
            return httpx.Response(200, json={"threadId": THREAD, "turnId": TURN, "messageId": MSG})
        return httpx.Response(404)


def adapter_for(fake: FakeNod, **kwargs) -> NodAdapter:
    http = httpx.AsyncClient(base_url="http://nod.test", transport=httpx.MockTransport(fake.handler))
    return NodAdapter(base_url="http://nod.test", token="secret-token", host_header="nod.example",
                      http=http, listen_events=False, poll_interval_s=0.01, **kwargs)


async def collect(adapter, events_to_dispatch=(), delay=0.02):
    out = []

    async def feed():
        for event in events_to_dispatch:
            await asyncio.sleep(delay)
            adapter.dispatch(event)

    feeder = asyncio.create_task(feed())
    async for e in adapter.respond(THREAD, UserMessage(text="What's on today?", request_id=MSG)):
        out.append(e)
    await feeder
    return out


def spoken(events):
    return "".join(e.text for e in events if isinstance(e, TextDelta))


async def test_pending_approval_blocks_and_sends_nothing():
    fake = FakeNod([state([assistant("a1", "Send it?", turn=OTHER_TURN, approval={"id": "p", "state": "pending"})])])
    events = await collect(adapter_for(fake))
    assert events == [Blocked(reason="approval_pending", spoken_notice=APPROVAL_PENDING_NOTICE)]
    assert fake.posts == []


async def test_the_blocking_approval_is_named():
    card = assistant("a1", "Book it?", turn=OTHER_TURN, approval={"id": "p", "state": "pending", "title": "Start booking"})
    events = await collect(adapter_for(FakeNod([state([card])])))
    assert events[0].spoken_notice == NAMED_APPROVAL_NOTICE.format(title="Start booking")


async def test_an_older_approval_does_not_block():
    # Nod reads free text as an answer only to the approval on the newest assistant message (14 Dec).
    old = assistant("a0", "Book it?", turn=OTHER_TURN, created="2026-12-11T10:00:00.000Z",
                    approval={"id": "p", "state": "pending", "title": "Start booking"})
    later = assistant("a1", "Anything else?", turn=OTHER_TURN, created="2026-12-11T11:00:00.000Z")
    fake = FakeNod([state([old, later]),
                    state([old, later, user_msg(), assistant("a2", "Hi.", created="2026-12-11T18:06:00.000Z")],
                          [turn("succeeded")])])
    events = await collect(adapter_for(fake))
    assert not any(isinstance(e, Blocked) for e in events)
    assert len(fake.posts) == 1


async def test_finished_approvals_do_not_block():
    done = assistant("a1", "Sent.", turn=OTHER_TURN, approval={"id": "p", "state": "done"})
    fake = FakeNod([state([done]), state([done, user_msg(), assistant("a2", "Hi.")], [turn("succeeded")])])
    events = await collect(adapter_for(fake))
    assert spoken(events) == "Hi."


async def test_message_body_carries_the_voice_instruction_and_nothing_that_answers():
    fake = FakeNod([state(), state([user_msg(), assistant("a1", "pong")], [turn("succeeded")])])
    await collect(adapter_for(fake))
    (body,) = fake.posts
    assert body["text"] == f"{VOICE_INSTRUCTION}\nWhat's on today?"
    assert body["displayText"] == f"{DISPLAY_MARKER}What's on today?"
    assert body["clientMessageId"] == MSG and body["threadId"] == THREAD
    assert not {"approvalAnswer", "questionAnswer", "cardChoice", "replyToMessageId"} & body.keys()
    assert fake.headers[0]["authorization"] == "Bearer secret-token"
    assert fake.headers[0]["host"] == "nod.example"


async def test_a_reply_that_never_streams_is_spoken_when_saved():
    # The Phase 0 "pong" turn: queued, running, then one saved message and no text deltas.
    fake = FakeNod([
        state(),
        state([user_msg()], [turn("queued")]),
        state([user_msg()], [turn("running")]),
        state([user_msg(), assistant("a1", "pong", stream="6ddb")], [turn("succeeded")]),
    ])
    events = await collect(adapter_for(fake), [
        {"type": "delta", "turnId": TURN, "streamId": "9e86", "text": "", "done": True},
    ])
    assert isinstance(events[0], Submitted) and events[0].assistant_turn_id == TURN
    assert Running() in events
    assert [e for e in events if isinstance(e, TextDelta)] == [TextDelta(text="pong", source="final")]
    assert events[-1] == Completed(streamed=False, delta_count=0, tool_steps=0, char_count=4)


async def test_streamed_text_is_not_repeated_when_the_message_is_saved():
    fake = FakeNod([
        state(),
        state([user_msg()], [turn("running")]),
        state([user_msg()], [turn("running")]),
        state([user_msg(), assistant("a1", "You have two meetings. First at ten.", stream="s1")],
              [turn("succeeded")]),
    ])
    events = await collect(adapter_for(fake), [
        {"type": "delta", "turnId": TURN, "streamId": "s1", "text": "You have two meetings. "},
        {"type": "delta", "turnId": TURN, "streamId": "s1", "text": "First at ten."},
        {"type": "refresh"},
    ], delay=0.001)
    deltas = [e for e in events if isinstance(e, TextDelta)]
    assert [d.source for d in deltas] == ["stream", "stream"]
    assert spoken(events) == "You have two meetings. First at ten."
    assert events[-1].streamed and events[-1].delta_count == 2


async def test_later_messages_are_spoken_as_they_are_saved():
    fake = FakeNod([
        state(),
        state([user_msg(), assistant("a1", "Let me check.", created="2026-12-11T18:05:40.000Z")], [turn("running")]),
        state([user_msg(), assistant("a1", "Let me check.", created="2026-12-11T18:05:40.000Z"),
               assistant("a2", "Nothing today.")], [turn("succeeded")]),
    ])
    events = await collect(adapter_for(fake))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Let me check.", "Nothing today."]


async def test_a_message_folded_into_a_running_turn_is_followed():
    earlier = assistant("a0", "Old reply to something else.", turn=OTHER_TURN, created="2026-12-11T18:05:30.000Z")
    fake = FakeNod([
        state(),
        state([earlier, user_msg(turn=OTHER_TURN)], [turn("succeeded"), turn("running", OTHER_TURN)]),
        state([earlier, user_msg(turn=OTHER_TURN), assistant("a1", "Done both.", turn=OTHER_TURN)],
              [turn("succeeded"), turn("succeeded", OTHER_TURN)]),
    ])
    events = await collect(adapter_for(fake))
    assert spoken(events) == "Done both."


async def test_an_approval_raised_by_this_turn_is_announced_not_read_out():
    card = assistant("a1", "Send the email to Sam?", approval={"id": "p", "state": "pending"})
    fake = FakeNod([state(), state([user_msg(), card], [turn("waiting")])])
    events = await collect(adapter_for(fake))
    assert spoken(events).strip() == APPROVAL_REQUESTED_NOTICE
    assert "Sam" not in spoken(events)
    assert isinstance(events[-1], Completed)


async def test_a_question_is_read_out_so_it_can_be_answered_by_voice():
    q = assistant("a1", "Tuesday or Wednesday?", answerChoices={"choices": []})
    fake = FakeNod([state(), state([user_msg(), q], [turn("waiting")])])
    events = await collect(adapter_for(fake))
    assert spoken(events) == "Tuesday or Wednesday?"


async def test_failed_turn_reports_failure():
    fake = FakeNod([state(), state([user_msg()], [{**turn("failed"), "error": "model_required"}])])
    events = await collect(adapter_for(fake))
    assert isinstance(events[-1], Failed) and events[-1].code == "nod_turn_failed"


async def test_server_error_is_retried_with_the_same_id_then_succeeds():
    fake = FakeNod([state(), state([user_msg(), assistant("a1", "ok")], [turn("succeeded")])],
                   post_statuses=[502, 200])
    events = await collect(adapter_for(fake))
    assert len(fake.posts) == 2 and fake.posts[0] == fake.posts[1]
    assert spoken(events) == "ok"


async def test_client_errors_are_not_retried():
    fake = FakeNod([state()], post_statuses=[409])
    events = await collect(adapter_for(fake))
    assert len(fake.posts) == 1
    assert isinstance(events[-1], Failed) and events[-1].code == "http_409"


async def test_a_slow_reply_is_deferred_to_the_chat_without_resending():
    fake = FakeNod([state(), state([user_msg()], [turn("running")])])
    events = await collect(adapter_for(fake, reply_timeout_s=0.2))
    assert events[-1] == Deferred(waited_s=0.2, spoken_notice=TIMEOUT_NOTICE)
    assert len(fake.posts) == 1


async def test_cancel_is_never_offered():
    adapter = adapter_for(FakeNod([state()]))
    assert adapter.capabilities.cancellation is False
    assert await adapter.cancel(MSG) is False


@pytest.mark.parametrize("line,expected", [
    ('data: {"type":"refresh"}', {"type": "refresh"}),
    (": keepalive", None),
    ("data: not json", None),
    ("", None),
])
def test_sse_lines(line, expected):
    assert parse_sse_line(line) == expected


async def first_follow_up(adapter, ids):
    gen = adapter.follow_ups(ids)
    try:
        return await asyncio.wait_for(anext(gen), timeout=0.5)
    except TimeoutError:
        return None
    finally:
        await gen.aclose()


def background_answer(id_, text, reply_to, **extra):
    return assistant(id_, text, turn=OTHER_TURN, created="2026-12-11T18:06:40.000Z",
                     replyToMessageId="ack", replyTo={"id": reply_to, "role": "user", "text": "x"}, **extra)


async def test_a_background_answer_to_one_of_our_messages_is_a_follow_up():
    fake = FakeNod([state([user_msg(), assistant("ack", "I'll check."), background_answer("b1", "Nothing on.", MSG)])])
    got = await first_follow_up(adapter_for(fake, follow_up_poll_s=0.01), {MSG})
    assert got == FollowUp(text="Nothing on.", reply_to_message_id=MSG, assistant_message_id="b1")


async def test_background_answers_to_other_messages_are_ignored():
    fake = FakeNod([state([background_answer("b1", "Not yours.", "someone-else")])])
    assert await first_follow_up(adapter_for(fake, follow_up_poll_s=0.01), {MSG}) is None


async def test_a_background_approval_is_announced_not_read_out():
    card = background_answer("b1", "Reply to Sam?", MSG, approval={"id": "p", "state": "pending"})
    got = await first_follow_up(adapter_for(FakeNod([state([card])]), follow_up_poll_s=0.01), {MSG})
    assert got.text == APPROVAL_REQUESTED_NOTICE


async def test_recent_chat_leaves_out_voice_calls():
    typed = {"id": "u1", "role": "user", "text": "Book the dentist", "turnId": "t1", "createdAt": T0}
    typed_reply = assistant("a1", "Booked for Tuesday.", turn="t1")
    voice = {"id": "u2", "role": "user", "text": f"{VOICE_INSTRUCTION}\nCapital of Portugal?",
             "displayText": f"{DISPLAY_MARKER}Capital of Portugal?", "turnId": "t2", "createdAt": T0}
    voice_reply = assistant("a2", "Lisbon.", turn="t2")
    late = assistant("a3", "Checked.", turn="t3", replyTo={"id": "u2"})
    adapter = adapter_for(FakeNod([state([typed, typed_reply, voice, voice_reply, late])]))
    assert await adapter.recent_messages(6) == [("user", "Book the dentist"), ("assistant", "Booked for Tuesday.")]
