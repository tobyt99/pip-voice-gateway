from pip_gateway.telemetry import events as ev
from pip_gateway.telemetry.metrics import derive

MS = 1_000_000  # nanoseconds


def e(event_type, at_ms, **attrs):
    return ev.Event(event_id=event_type, event_type=event_type, occurred_at="t", monotonic_ns=at_ms * MS,
                    session_id="s", turn_id="t1", attributes=attrs)


def full_turn(streamed=True):
    events = [
        e(ev.SPEECH_STARTED, 0),
        e(ev.SPEECH_ENDED, 3000, vad_stop_secs=0.8),
        e(ev.TURN_CONFIRMED, 2900),
        e(ev.STT_STARTED, 2900),
        e(ev.STT_COMPLETED, 3450, audio_us=2_500_000),
        e(ev.NOD_REQUEST_STARTED, 3460),
        e(ev.NOD_REQUEST_SUBMITTED, 3500, nod_turn_id="nt", nod_message_id="nm"),
        e(ev.NOD_TURN_RUNNING, 4500),
        e(ev.NOD_COMPLETED, 9000, streamed=streamed, delta_count=4 if streamed else 0, tool_steps=1),
        e(ev.TTS_STARTED, 6000),
        e(ev.TTS_FIRST_AUDIO, 6200),
        e(ev.TURN_CLOSED, 9500, outcome="completed"),
    ]
    if streamed:
        events.append(e(ev.NOD_FIRST_TOKEN, 5900))
    return events


def test_durations_are_microseconds_between_first_occurrences():
    m = derive(full_turn())
    assert m.values["speech_us"] == 3_000_000
    assert m.values["stt_us"] == 550_000
    assert m.values["stt_rtf"] == 0.22
    assert m.values["nod_submit_us"] == 40_000
    assert m.values["nod_queue_us"] == 1_040_000
    assert m.values["nod_ttft_us"] == 2_440_000
    assert m.values["nod_total_us"] == 5_540_000
    assert m.values["tts_ttfa_us"] == 200_000
    assert m.outcome == "completed"
    assert (m.nod_turn_id, m.nod_message_id, m.streamed, m.tool_steps) == ("nt", "nm", True, 1)


def test_speech_end_is_corrected_for_the_vad_silence_window():
    m = derive(full_turn())
    # Speech really ended at 3000 - 800 = 2200 ms.
    assert m.values["endpointing_us"] == 700_000
    assert m.values["e2e_us"] == 4_000_000


def test_non_streamed_reply_has_no_first_token_and_says_why():
    m = derive(full_turn(streamed=False))
    assert m.values["nod_ttft_us"] is None
    assert m.status["nod_ttft_us"] == "not_streamed"


def test_missing_events_are_absent_not_zero():
    m = derive([e(ev.SPEECH_STARTED, 0), e(ev.TURN_CLOSED, 10, outcome="empty")])
    assert m.values["stt_us"] is None and m.status["stt_us"] == "absent"
    assert m.outcome == "empty"
