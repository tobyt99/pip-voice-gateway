import json
import sqlite3

import pytest
from pipecat.frames.frames import (
    TranscriptionFrame,
    TTSSpeakFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.tests.utils import SleepFrame, run_test

from pip_gateway.adapters.mock import APPROVAL_NOTICE, MockAdapter
from pip_gateway.telemetry.store import Telemetry
from pip_gateway.voice.turn_processor import UNREACHABLE_NOTICE, VoiceTurnProcessor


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


def processor(adapter, telemetry):
    return VoiceTurnProcessor(adapter=adapter, telemetry=telemetry, session_id="s1",
                              configuration_id="sha256:test", close_timeout_s=0.05)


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


async def test_speech_during_a_turn_is_ignored_and_recorded(telemetry):
    adapter = MockAdapter(first_token_delay_s=0.3)
    frames = utterance("first") [:4] + [
        VADUserStartedSpeakingFrame(start_secs=0.2),
        VADUserStoppedSpeakingFrame(stop_secs=0.8),
        TranscriptionFrame("second", "", "2026-12-12T00:00:00Z", finalized=True),
        SleepFrame(sleep=0.6),
    ]
    await run_test(processor(adapter, telemetry), frames_to_send=frames)
    assert [m.text for m in adapter.sent] == ["first"]
    ignored = await rows(telemetry, "SELECT attributes FROM events WHERE event_type = 'turn.ignored'")
    assert len(ignored) == 2  # the speech start and its transcript
    assert all("second" not in r["attributes"] for r in ignored)


async def test_transcripts_are_not_stored(telemetry):
    adapter = MockAdapter()
    await run_test(processor(adapter, telemetry), frames_to_send=utterance("my bank PIN is four four two one"))
    await telemetry.stop()
    assert b"four four two one" not in open(telemetry.db_path, "rb").read()
