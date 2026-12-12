"""Derive one turn's metrics from its events (spec 8.4, ADR-004).

A metric that did not happen is None with status `absent`, never zero.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

from pip_gateway.telemetry import events as ev

METHODS = {
    "speech_us": "server: VAD speech.started to speech.ended",
    "endpointing_us": "server: estimated speech end (speech.ended minus VAD stop_secs) to turn.confirmed",
    "stt_us": "server monotonic: stt.started to stt.completed",
    "stt_rtf": "stt_us divided by transcribed audio length",
    "nod_submit_us": "server monotonic: nod.request.started to POST /api/messages returning",
    "nod_queue_us": "proxy: nod.request.started to the gateway first seeing Nod's turn leave queued",
    "nod_ttft_us": "server monotonic: nod.request.started to first streamed text delta",
    "nod_total_us": "server monotonic: nod.request.started to reply complete",
    "tts_ttfa_us": "server monotonic: first tts.started to first synthesised audio frame",
    "e2e_us": "server: estimated speech end to first synthesised audio frame; excludes network and browser playback",
    "interruption_us": "server: estimated start of the user's speech to the interruption reaching the output; "
                       "excludes network and browser playback",
}


@dataclass
class TurnMetrics:
    values: dict[str, int | float | None] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)
    outcome: str = "abandoned"
    started_ns: int | None = None
    nod_turn_id: str | None = None
    nod_message_id: str | None = None
    streamed: bool | None = None
    delta_count: int | None = None
    tool_steps: int | None = None


def derive(turn_events: Iterable[ev.Event]) -> TurnMetrics:
    first: dict[str, ev.Event] = {}
    for e in sorted(turn_events, key=lambda e: e.monotonic_ns):
        first.setdefault(e.event_type, e)

    m = TurnMetrics()
    m.started_ns = min((e.monotonic_ns for e in first.values()), default=None)

    def span(start: str, end: str) -> int | None:
        if start in first and end in first:
            return (first[end].monotonic_ns - first[start].monotonic_ns) // 1000
        return None

    speech_end_ns = None
    if ev.SPEECH_ENDED in first:
        stop_secs = float(first[ev.SPEECH_ENDED].attributes.get("vad_stop_secs", 0.0))
        speech_end_ns = first[ev.SPEECH_ENDED].monotonic_ns - int(stop_secs * 1e9)

    def since_speech_end(end: str) -> int | None:
        if speech_end_ns is not None and end in first:
            return (first[end].monotonic_ns - speech_end_ns) // 1000
        return None

    values: dict[str, int | float | None] = {
        "speech_us": span(ev.SPEECH_STARTED, ev.SPEECH_ENDED),
        "endpointing_us": since_speech_end(ev.TURN_CONFIRMED),
        "stt_us": span(ev.STT_STARTED, ev.STT_COMPLETED),
        "nod_submit_us": span(ev.NOD_REQUEST_STARTED, ev.NOD_REQUEST_SUBMITTED),
        "nod_queue_us": span(ev.NOD_REQUEST_STARTED, ev.NOD_TURN_RUNNING),
        "nod_ttft_us": span(ev.NOD_REQUEST_STARTED, ev.NOD_FIRST_TOKEN),
        "nod_total_us": span(ev.NOD_REQUEST_STARTED, ev.NOD_COMPLETED),
        "tts_ttfa_us": span(ev.TTS_STARTED, ev.TTS_FIRST_AUDIO),
        "e2e_us": since_speech_end(ev.TTS_FIRST_AUDIO),
        "stt_rtf": None,
        "interruption_us": span(ev.INTERRUPTION_DETECTED, ev.INTERRUPTION_COMPLETED),
    }
    if values["stt_us"] is not None and ev.STT_COMPLETED in first:
        audio_us = first[ev.STT_COMPLETED].attributes.get("audio_us")
        if audio_us:
            values["stt_rtf"] = round(values["stt_us"] / audio_us, 4)

    m.values = values
    m.status = {k: ("measured" if v is not None else "absent") for k, v in values.items()}

    if ev.NOD_REQUEST_SUBMITTED in first:
        attrs = first[ev.NOD_REQUEST_SUBMITTED].attributes
        m.nod_turn_id = attrs.get("nod_turn_id")
        m.nod_message_id = attrs.get("nod_message_id")
    if ev.NOD_COMPLETED in first:
        attrs = first[ev.NOD_COMPLETED].attributes
        m.streamed = bool(attrs.get("streamed"))
        m.delta_count = attrs.get("delta_count")
        m.tool_steps = attrs.get("tool_steps")
        if not m.streamed:
            # Nod never streamed this reply, so time to first token cannot exist.
            m.status["nod_ttft_us"] = "not_streamed"
    if ev.TURN_CLOSED in first:
        m.outcome = first[ev.TURN_CLOSED].attributes.get("outcome", "completed")
    return m
