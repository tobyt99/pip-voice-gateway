import asyncio
import json
import sqlite3

import pytest
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.tests.utils import SleepFrame, run_test

from pip_gateway.adapters.base import Deferred, Submitted
from pip_gateway.adapters.mock import APPROVAL_NOTICE, MockAdapter
from pip_gateway.telemetry.store import Telemetry
from pip_gateway.voice.turn_processor import HOLDING_LINE, UNREACHABLE_NOTICE, Turn, VoiceTurnProcessor


@pytest.fixture
async def telemetry(tmp_path):
    t = Telemetry(str(tmp_path / "t.sqlite"))
    await t.start()
    yield t
    await t.stop()


def utterance(text, stop_secs=0.8):
    return [
        VADUserStartedSpeakingFrame(start_secs=0.2),
        SleepFrame(sleep=0.05),
        VADUserStoppedSpeakingFrame(stop_secs=stop_secs),
        TranscriptionFrame(text, "", "2026-12-12T00:00:00Z", finalized=True),
        SleepFrame(sleep=0.2),
    ]


def processor(adapter, telemetry, **kwargs):
    kwargs.setdefault("close_timeout_s", 0.05)
    return VoiceTurnProcessor(adapter=adapter, telemetry=telemetry, session_id="s1",
                              configuration_id="sha256:test", **kwargs)


async def rows(telemetry, sql):
    await telemetry.stop()
    conn = sqlite3.connect(telemetry.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def spoken(frames):
    return [f.text for f in frames if isinstance(f, TTSSpeakFrame)]


async def test_a_turn_speaks_the_reply_sentence_by_sentence(telemetry):
    adapter = MockAdapter(replies={"whats on today": "You have **two** meetings. The first is at ten."})
    down, _ = await run_test(processor(adapter, telemetry), frames_to_send=utterance("What's on today?"))

    assert spoken(down) == ["You have two meetings.", "The first is at ten."]
    assert [m.text for m in adapter.sent] == ["What's on today?"]

    (turn,) = await rows(telemetry, "SELECT * FROM turns")
    assert turn["outcome"] == "completed"
    assert turn["streamed"] == 1 and turn["nod_ttft_us"] is not None
    assert turn["stt_us"] is not None and turn["nod_total_us"] is not None
    # No audio output in this harness, so first audio is absent, not zero.
    assert turn["tts_ttfa_us"] is None
    assert json.loads(turn["metric_status"])["e2e_us"] == "absent"


async def test_pending_approval_speaks_the_notice_and_sends_nothing(telemetry):
    adapter = MockAdapter(approval_pending=True)
    down, _ = await run_test(processor(adapter, telemetry), frames_to_send=utterance("yes"))

    assert spoken(down) == [APPROVAL_NOTICE]
    assert adapter.sent == []
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "blocked"


async def test_an_adapter_crash_ends_the_turn_with_a_spoken_apology(telemetry):
    class Broken(MockAdapter):
        async def respond(self, session_id, message):
            raise RuntimeError("connection refused")
            yield  # pragma: no cover

    down, _ = await run_test(processor(Broken(), telemetry), frames_to_send=utterance("hello"))
    assert spoken(down) == [UNREACHABLE_NOTICE]
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "failed"
    (error,) = await rows(telemetry, "SELECT component, error_type FROM errors")
    assert (error["component"], error["error_type"]) == ("nod", "RuntimeError")


async def test_an_empty_transcript_closes_the_turn_without_calling_the_assistant(telemetry):
    adapter = MockAdapter()
    down, _ = await run_test(processor(adapter, telemetry), frames_to_send=utterance("   "))
    assert spoken(down) == [] and adapter.sent == []
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "empty"


async def test_carrying_on_while_being_transcribed_joins_the_same_turn(telemetry):
    adapter = MockAdapter(first_token_delay_s=0.3)
    frames = utterance("first") [:4] + [
        VADUserStartedSpeakingFrame(start_secs=0.2),
        VADUserStoppedSpeakingFrame(stop_secs=0.8),
        TranscriptionFrame("second", "", "2026-12-12T00:00:00Z", finalized=True),
        SleepFrame(sleep=0.6),
    ]
    await run_test(processor(adapter, telemetry), frames_to_send=frames)
    # Words said while "first" was being transcribed used to be dropped (14 Dec).
    assert [m.text for m in adapter.sent] == ["first second"]
    assert len(await rows(telemetry, "SELECT 1 FROM events WHERE event_type = 'turn.extended'")) == 1
    assert not await rows(telemetry, "SELECT 1 FROM events WHERE event_type = 'turn.ignored'")
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "completed"


async def test_transcripts_are_not_stored(telemetry):
    adapter = MockAdapter()
    await run_test(processor(adapter, telemetry), frames_to_send=utterance("my bank PIN is four four two one"))
    await telemetry.stop()
    assert b"four four two one" not in open(telemetry.db_path, "rb").read()


async def test_a_slow_reply_gets_the_holding_line_first_and_again_while_quiet(telemetry):
    adapter = MockAdapter(replies={"hello": "Hi there."}, first_token_delay_s=0.45)
    frames = utterance("hello")[:4] + [SleepFrame(sleep=0.7)]
    down, _ = await run_test(processor(adapter, telemetry, hold_first_s=0.1, hold_repeat_s=0.2),
                             frames_to_send=frames)
    said = spoken(down)
    assert said[-1] == "Hi there." and set(said[:-1]) == {HOLDING_LINE}
    assert len(said) - 1 >= 2  # once after 0.1 s, again after each 0.2 s of quiet
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "completed"
    holds = await rows(telemetry, "SELECT 1 FROM events WHERE event_type = 'holding.spoken'")
    assert len(holds) == len(said) - 1


async def test_a_quick_reply_gets_no_holding_line(telemetry):
    adapter = MockAdapter(replies={"hello": "Hi there."})
    down, _ = await run_test(processor(adapter, telemetry, hold_first_s=0.1), frames_to_send=utterance("hello"))
    assert spoken(down) == ["Hi there."]


async def test_a_deferred_reply_is_announced_and_frees_the_call(telemetry):
    class Slow(MockAdapter):
        async def respond(self, session_id, message):
            yield Submitted(assistant_turn_id="t", assistant_message_id="m")
            yield Deferred(waited_s=120.0, spoken_notice="Pip's still working on that.")

    down, _ = await run_test(processor(Slow(), telemetry), frames_to_send=utterance("hello"))
    assert spoken(down) == ["Pip's still working on that."]
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "deferred"
    assert await rows(telemetry, "SELECT 1 FROM errors") == []


async def test_a_call_that_ends_mid_reply_records_the_turn_as_abandoned(telemetry):
    adapter = MockAdapter(first_token_delay_s=5.0)
    await run_test(processor(adapter, telemetry), frames_to_send=utterance("hello")[:4])
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "abandoned"


async def test_holding_line_audio_does_not_count_as_the_replys_first_audio(telemetry):
    proc = processor(MockAdapter(), telemetry)
    turn = Turn(turn_id="t", vad_started_ns=0, spoke=True, segments_pushed=2, first_reply_segment=1)
    proc._turn = turn
    proc._send_ui_soon = lambda message: None  # no pipeline here to carry call-page messages
    proc.on_tts_audio()  # still the holding line
    assert not turn.first_audio
    proc.on_tts_stopped()  # holding line finished
    proc.on_tts_audio()  # the reply
    assert turn.first_audio


async def test_a_background_answer_is_spoken_after_the_reply_as_its_own_turn(telemetry):
    adapter = MockAdapter(replies={"whats on tomorrow": "I'll check your calendar."},
                          follow_up_reply="Nothing tomorrow. Enjoy the day off.", follow_up_delay_s=0.2)
    frames = utterance("What's on tomorrow?") + [SleepFrame(sleep=0.5)]
    down, _ = await run_test(processor(adapter, telemetry), frames_to_send=frames)
    assert spoken(down) == ["I'll check your calendar.", "Nothing tomorrow.", "Enjoy the day off."]
    turns = await rows(telemetry, "SELECT outcome FROM turns ORDER BY started_at")
    assert [t["outcome"] for t in turns] == ["completed", "follow_up"]
    (event,) = await rows(telemetry, "SELECT attributes FROM events WHERE event_type = 'nod.follow_up'")
    assert "Nothing" not in event["attributes"]


async def test_a_background_answer_waits_for_the_turn_in_progress(telemetry):
    adapter = MockAdapter(first_token_delay_s=0.3, follow_up_reply="Background answer.")
    frames = utterance("hello")[:4] + [SleepFrame(sleep=0.6)]
    down, _ = await run_test(processor(adapter, telemetry), frames_to_send=frames)
    said = spoken(down)
    # The follow-up is ready almost at once but is held until the reply has been spoken.
    assert said[-1] == "Background answer." and len(said) > 1


def follow_on(text, sleep=0.3):
    """A second utterance sent while the first is still going."""
    return [
        VADUserStartedSpeakingFrame(start_secs=0.2),
        VADUserStoppedSpeakingFrame(stop_secs=0.2),
        TranscriptionFrame(text, "", "2026-12-12T00:00:00Z", finalized=True),
        SleepFrame(sleep=sleep),
    ]


async def test_speaking_while_pip_talks_interrupts_it(telemetry):
    adapter = MockAdapter(replies={"hello": "First sentence. Second sentence."})
    frames = utterance("hello") + follow_on("stop", sleep=0.3)
    # No TTS in this harness, so Pip's sentences stay queued (audible) until the backstop.
    down, _ = await run_test(processor(adapter, telemetry, close_timeout_s=5), frames_to_send=frames)
    assert any(isinstance(f, InterruptionFrame) for f in down)
    assert [m.text for m in adapter.sent] == ["hello", "stop"]
    turns = await rows(telemetry, "SELECT outcome, interruption_us FROM turns ORDER BY started_at")
    # The second reply never finishes "playing" here (no TTS), so the call ends it as abandoned.
    assert [t["outcome"] for t in turns] == ["interrupted", "abandoned"]
    assert turns[0]["interruption_us"] is not None


async def test_speaking_while_pip_thinks_sends_the_words_and_takes_over(telemetry):
    adapter = MockAdapter(replies={"whats on tomorrow": "Old answer.", "actually thursday": "Thursday answer."},
                          first_token_delay_s=0.4)
    frames = utterance("What's on tomorrow?")[:4] + [SleepFrame(sleep=0.1)] + follow_on("Actually, Thursday.", 0.8)
    down, _ = await run_test(processor(adapter, telemetry), frames_to_send=frames)
    assert [m.text for m in adapter.sent] == ["What's on tomorrow?", "Actually, Thursday."]
    assert spoken(down) == ["Thursday answer."]  # the superseded reply stays in the chat
    assert not any(isinstance(f, InterruptionFrame) for f in down)
    turns = await rows(telemetry, "SELECT outcome FROM turns ORDER BY started_at")
    assert [t["outcome"] for t in turns] == ["superseded", "completed"]


async def test_the_got_it_tone_plays_when_the_turn_ends(telemetry):
    adapter = MockAdapter()
    down, _ = await run_test(processor(adapter, telemetry, got_it_cue=True), frames_to_send=utterance("hello"))
    tones = [f for f in down if type(f) is OutputAudioRawFrame]
    assert len(tones) == 1 and tones[0].sample_rate == 16000
    assert len(await rows(telemetry, "SELECT 1 FROM events WHERE event_type = 'audio.cue.played'")) == 1


async def test_no_tone_unless_asked(telemetry):
    down, _ = await run_test(processor(MockAdapter(), telemetry), frames_to_send=utterance("hello"))
    assert not [f for f in down if type(f) is OutputAudioRawFrame]



def ui(frames, kind):
    return [f.message for f in frames
            if type(f).__name__ == "OutputTransportMessageUrgentFrame" and f.message.get("type") == kind]


async def test_the_call_page_sees_states_and_both_sides_of_the_conversation(telemetry):
    adapter = MockAdapter(replies={"hello": "Hi there."})
    down, _ = await run_test(processor(adapter, telemetry), frames_to_send=utterance("hello"))
    states = [m["state"] for m in ui(down, "state")]
    assert states[:4] == ["listening", "hearing", "transcribing", "thinking"] and "speaking" in states
    said = [(m["role"], m["text"]) for m in ui(down, "transcript")]
    assert said == [("user", "hello"), ("pip", "Hi there.")]


async def test_the_stop_button_silences_pip(telemetry):
    adapter = MockAdapter(replies={"hello": "One. Two. Three."})
    proc = processor(adapter, telemetry, close_timeout_s=5)

    async def press_stop():
        await asyncio.sleep(0.5)
        await proc.stop_speaking()

    task = asyncio.create_task(press_stop())
    down, _ = await run_test(proc, frames_to_send=utterance("hello") + [SleepFrame(sleep=0.5)])
    await task
    assert any(isinstance(f, InterruptionFrame) for f in down)
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "stopped"


async def test_a_long_reply_can_be_interrupted_after_it_is_fully_synthesised(telemetry):
    # Pipecat reports "stopped" then "started" between segments. With every
    # segment already synthesised, that first stop used to close the turn (14 Dec).
    adapter = MockAdapter(replies={"hello": "One. Two. Three."})
    proc = processor(adapter, telemetry, close_timeout_s=5)

    async def synthesise_all():
        await asyncio.sleep(0.3)
        for _ in range(3):
            proc.on_tts_stopped()

    task = asyncio.create_task(synthesise_all())
    frames = utterance("hello") + [SleepFrame(sleep=0.2), BotStartedSpeakingFrame(), SleepFrame(sleep=0.1),
                                   BotStoppedSpeakingFrame(), BotStartedSpeakingFrame(), SleepFrame(sleep=0.5)]
    down, _ = await run_test(proc, frames_to_send=frames + follow_on("wait"))
    await task
    assert any(isinstance(f, InterruptionFrame) for f in down)
    turns = await rows(telemetry, "SELECT outcome FROM turns ORDER BY started_at")
    assert turns[0]["outcome"] == "interrupted"


async def test_a_reply_closes_once_the_output_stays_quiet(telemetry):
    adapter = MockAdapter(replies={"hello": "One."})
    proc = processor(adapter, telemetry, close_timeout_s=5)

    async def synthesise():
        await asyncio.sleep(0.3)
        proc.on_tts_stopped()

    task = asyncio.create_task(synthesise())
    frames = utterance("hello") + [SleepFrame(sleep=0.2), BotStartedSpeakingFrame(), SleepFrame(sleep=0.1),
                                   BotStoppedSpeakingFrame(), SleepFrame(sleep=0.6)]
    await run_test(proc, frames_to_send=frames)
    await task
    (turn,) = await rows(telemetry, "SELECT outcome FROM turns")
    assert turn["outcome"] == "completed"
