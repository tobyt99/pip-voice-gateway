"""The front adapter (ADR-005) with a scripted front model and the mock Nod."""

import asyncio

import pytest

from pip_gateway.adapters.base import Completed, Progress, TextDelta, UserMessage
from pip_gateway.adapters.front import FALLBACK_NOTICE, NOT_CAUGHT, FrontAdapter
from pip_gateway.adapters.front_model import FrontDone, FrontModelError, TextChunk, ToolCall
from pip_gateway.adapters.mock import APPROVAL_NOTICE, MockAdapter
from pip_gateway.telemetry.store import Telemetry


class ScriptedFront:
    """Answers each request with the next scripted reply; records what it was sent."""

    name = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen: list[list[dict]] = []

    async def stream(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        for event in reply:
            yield event
        yield FrontDone(cost_usd=0.0001)

    async def close(self):
        pass


def say(*chunks):
    return [TextChunk(c) for c in chunks]


def hand_off(line, request):
    return [TextChunk(line), ToolCall(call_id="c1", name="ask_pip", arguments={"request": request})]


@pytest.fixture
async def telemetry(tmp_path):
    t = Telemetry(str(tmp_path / "t.sqlite"))
    await t.start()
    yield t
    await t.stop()


async def make(front, nod, telemetry, **kwargs):
    adapter = FrontAdapter(front=front, nod=nod, telemetry=telemetry, session_id="s1", configuration_id="c",
                           guide="You are Pip.", **kwargs)
    session = await adapter.create_session("toby")
    return adapter, session


async def turn(adapter, session, text):
    return [e async for e in adapter.respond(session, UserMessage(text=text, request_id="r1"))]


def spoken(events):
    return "".join(e.text for e in events if isinstance(e, TextDelta))


async def next_follow_up(adapter, timeout=1.0):
    gen = adapter.follow_ups(set())
    try:
        return await asyncio.wait_for(anext(gen), timeout)
    except TimeoutError:
        return None
    finally:
        await gen.aclose()


async def test_general_questions_are_answered_without_nod(telemetry):
    nod = MockAdapter()
    adapter, session = await make(ScriptedFront(say("Fifty", "-six.")), nod, telemetry)
    events = await turn(adapter, session, "What's seven times eight?")
    assert spoken(events) == "Fifty-six."
    assert isinstance(events[-1], Completed)
    assert nod.sent == []


async def test_a_handoff_speaks_the_bridge_line_and_retells_nods_answer(telemetry):
    nod = MockAdapter(replies={"whats on tomorrow": "Dentist at 9 and lunch with Sam at 1."})
    front = ScriptedFront(hand_off("Let me check.", "What's on tomorrow?"),
                          say("You've got the dentist at nine, then lunch with Sam at one."))
    adapter, session = await make(front, nod, telemetry)
    events = await turn(adapter, session, "What have I got on tomorrow?")
    assert spoken(events) == "Let me check."
    assert any(isinstance(e, Progress) and e.kind == "tool" for e in events)
    follow_up = await next_follow_up(adapter)
    assert follow_up.text == "You've got the dentist at nine, then lunch with Sam at one."
    assert [m.text for m in nod.sent] == ["What's on tomorrow?"]
    # The model saw Nod's answer, and the tool call was answered so the history stays valid.
    retell_input = front.seen[1]
    assert retell_input[-1]["role"] == "user" and "Dentist at 9" in retell_input[-1]["content"]
    assert any(m["role"] == "tool" and m["tool_call_id"] == "c1" for m in retell_input)


async def test_a_result_with_nothing_new_is_not_spoken(telemetry):
    nod = MockAdapter(replies={"check the boiler": "I'll check."})
    front = ScriptedFront(hand_off("On it.", "Check the boiler"), say("SK", "IP"))
    adapter, session = await make(front, nod, telemetry)
    await turn(adapter, session, "Is the boiler OK?")
    assert await next_follow_up(adapter, timeout=0.5) is None


async def test_a_reply_that_starts_like_skip_is_not_clipped(telemetry):
    adapter, session = await make(ScriptedFront(say("S", "ure, ", "go ahead.")), MockAdapter(), telemetry)
    assert spoken(await turn(adapter, session, "Can I ask something?")) == "Sure, go ahead."


async def test_if_the_front_model_fails_the_words_go_straight_to_nod(telemetry):
    nod = MockAdapter(replies={"whats the time in tokyo": "It's 2am in Tokyo."})
    adapter, session = await make(ScriptedFront(FrontModelError("http_502")), nod, telemetry)
    events = await turn(adapter, session, "What's the time in Tokyo?")
    assert spoken(events) == FALLBACK_NOTICE
    follow_up = await next_follow_up(adapter)
    assert follow_up.text == "It's 2am in Tokyo."  # spoken as written, not retold
    assert [m.text for m in nod.sent] == ["What's the time in Tokyo?"]


async def test_a_waiting_approval_reaches_the_front_model_as_a_notice_and_nothing_is_sent(telemetry):
    nod = MockAdapter(approval_pending=True)
    front = ScriptedFront(hand_off("Sure.", "Send the email to Sam"),
                          say("That's waiting for your approval in Telegram."))
    adapter, session = await make(front, nod, telemetry)
    await turn(adapter, session, "Yes, send it.")
    follow_up = await next_follow_up(adapter)
    assert follow_up.text == "That's waiting for your approval in Telegram."
    assert nod.sent == []
    assert APPROVAL_NOTICE in front.seen[1][-1]["content"]


async def test_a_long_wait_gets_one_reminder(telemetry):
    nod = MockAdapter(first_token_delay_s=1.0)
    front = ScriptedFront(hand_off("Let me check.", "Anything from Sam?"), say("Nothing from Sam."))
    adapter, session = await make(front, nod, telemetry, still_waiting_s=0.1)
    await turn(adapter, session, "Anything from Sam?")
    reminder = await next_follow_up(adapter, timeout=0.5)
    assert reminder is not None and "Still working" in reminder.text


async def test_the_call_summary_covers_only_front_model_turns(telemetry):
    nod = MockAdapter(replies={"whats on": "Nothing."})
    front = ScriptedFront(hand_off("Let me check.", "What's on?"), say("You're free."))
    adapter, session = await make(front, nod, telemetry)
    await turn(adapter, session, "What's on?")
    assert await adapter.call_summary() is None  # everything already went to Nod

    front2 = ScriptedFront(say("A heat pump moves heat rather than making it."),
                           say("Toby asked how heat pumps work."))
    adapter2, session2 = await make(front2, MockAdapter(), telemetry)
    await turn(adapter2, session2, "How does a heat pump work?")
    assert await adapter2.call_summary() == "Toby asked how heat pumps work."


async def test_after_an_interruption_the_model_is_told_toby_cut_in(telemetry):
    front = ScriptedFront(say("A long answer."), say("Sure."))
    adapter, session = await make(front, MockAdapter(), telemetry)
    await turn(adapter, session, "Tell me about heat pumps.")
    adapter.on_interrupted()
    await turn(adapter, session, "Hang on.")
    assert "cut in" in front.seen[1][-1]["content"] and front.seen[1][-1]["content"].endswith("Hang on.")


async def test_toby_is_never_answered_with_silence(telemetry):
    front = ScriptedFront(say("SKIP"))
    adapter, session = await make(front, MockAdapter(), telemetry)
    said = spoken(await turn(adapter, session, "Are you still there?"))
    assert said == NOT_CAUGHT


async def test_a_request_stays_open_until_its_real_answer_is_spoken(telemetry):
    # Nod first says it will check (retold as SKIP), and answers properly later.
    nod = MockAdapter(replies={"anything from sam": "I'll check."}, follow_up_reply="Sam replied: yes.",
                      follow_up_delay_s=0.3)
    front = ScriptedFront(hand_off("Let me look.", "Anything from Sam?"), say("SKIP"), say("Sam said yes."))
    adapter, session = await make(front, nod, telemetry)
    await turn(adapter, session, "Anything from Sam?")
    await asyncio.sleep(0.15)
    assert adapter.pending_work == 1
    answer = await next_follow_up(adapter, timeout=2.0)
    assert answer is not None and answer.text == "Sam said yes."
    assert adapter.pending_work == 0
