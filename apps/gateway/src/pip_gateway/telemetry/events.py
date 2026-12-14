"""Event names (spec 8.3) and the event record.

Events marked "gateway" are additions for what Phase 0 found about Nod.
"""

from dataclasses import dataclass, field

SESSION_STARTED = "session.started"
SESSION_ENDED = "session.ended"
SPEECH_STARTED = "speech.started"
SPEECH_ENDED = "speech.ended"
TURN_CONFIRMED = "turn.confirmed"
TURN_CLOSED = "turn.closed"  # gateway: triggers the derived `turns` row
TURN_DECISION = "turn.decision"  # gateway: how the end of the user's turn was decided (smart turn or silence)
CUE_PLAYED = "audio.cue.played"  # gateway: the "got it" tone
TURN_IGNORED = "turn.ignored"  # gateway: speech arrived while a turn was in progress (no barge-in until Phase 2)
TURN_EXTENDED = "turn.extended"  # gateway: the user carried on while their last words were being transcribed
STT_PROCESSING = "stt.processing"  # gateway: Whisper's own compute time, from Pipecat metrics
AUDIO_OUTPUT_STARTED = "audio.output.started"  # gateway: server output transport began sending audio
AUDIO_OUTPUT_STOPPED = "audio.output.stopped"  # gateway: server output transport went quiet
STT_STARTED = "stt.started"
STT_COMPLETED = "stt.completed"
NOD_REQUEST_STARTED = "nod.request.started"
NOD_REQUEST_SUBMITTED = "nod.request.submitted"  # gateway: POST returned
NOD_REQUEST_BLOCKED = "nod.request.blocked"  # gateway: approval guard held the utterance back
NOD_TURN_RUNNING = "nod.turn.running"  # gateway: Nod left `queued`
NOD_PROGRESS = "nod.progress"  # gateway: Nod `activity` item
NOD_DEFERRED = "nod.response.deferred"  # gateway: stopped waiting; the reply will land in the chat
FRONT_REQUEST_STARTED = "front.request.started"  # gateway: the fast front model was asked (ADR-005)
FRONT_FIRST_TOKEN = "front.first_token"  # gateway: its first word or tool call
FRONT_COMPLETED = "front.completed"  # gateway: its reply finished (handoffs, cost)
HANDOFF_STARTED = "handoff.started"  # gateway: the front model handed a request to Nod
CALL_SUMMARY_POSTED = "call.summary.posted"  # gateway: the end-of-call summary went to the Nod chat
HANDOFF_COMPLETED = "handoff.completed"  # gateway: Nod's answer to a handoff arrived (or failed)
NOD_FOLLOW_UP = "nod.follow_up"  # gateway: a background answer to an earlier message on this call
HOLDING_SPOKEN = "holding.spoken"  # gateway: "still working" line spoken while waiting for Nod
NOD_FIRST_TOKEN = "nod.response.first_token"
NOD_COMPLETED = "nod.response.completed"
TTS_STARTED = "tts.started"
TTS_FIRST_AUDIO = "tts.first_audio"
TTS_COMPLETED = "tts.completed"
PLAYBACK_STARTED = "audio.playback.started"
PLAYBACK_COMPLETED = "audio.playback.completed"
INTERRUPTION_DETECTED = "interruption.detected"
INTERRUPTION_COMPLETED = "interruption.completed"
REQUEST_CANCELLED = "request.cancelled"
ERROR_OCCURRED = "error.occurred"
SYSTEM_SAMPLED = "system.sampled"
CONFIGURATION_REGISTERED = "configuration.registered"  # gateway
TELEMETRY_DROPPED = "telemetry.dropped"  # gateway

LOW_PRIORITY = frozenset({SYSTEM_SAMPLED})

# Attribute keys that could carry what was said. They are never stored
# (ADR-004); callers should record counts such as `char_count` instead.
CONTENT_KEYS = frozenset({"text", "transcript", "reply", "content", "utterance", "message", "words"})


@dataclass(frozen=True)
class Event:
    event_id: str
    event_type: str
    occurred_at: str
    monotonic_ns: int
    session_id: str | None = None
    turn_id: str | None = None
    request_id: str | None = None
    configuration_id: str | None = None
    attributes: dict = field(default_factory=dict)
