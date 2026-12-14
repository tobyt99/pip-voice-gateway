"""The one gateway-specific stage in the Pipecat pipeline.

It sits between speech-to-text and text-to-speech. It owns the turns: it
assigns ids, hands each transcript to the assistant adapter, turns the reply
into sentences for TTS, and emits the timing events in spec 8.3.

Two turns can be live at once: one the user is speaking (`listening`), and
one Pip is answering (`responding`, which owns the voice output).

- Speaking while Pip talks interrupts it: the voice stops at once and the
  unspoken rest of that reply stays in the chat. Nod's work is never stopped.
- Speaking while Pip is still thinking sends the new words to Nod too. Nod
  folds them into the running turn or queues them; the new turn takes over
  the voice and the earlier one closes as `superseded`.
- Pip sometimes answers later, from a background task. Those follow-ups are
  spoken as their own turn as soon as nothing else is happening.
- Speaking again while the last words are still being transcribed carries
  on the same turn: both parts go to Pip together.

The call page is kept up to date over the WebRTC data channel: the call
state, what was heard and said (shown only, never stored), and per-turn
timings for developer mode.
"""

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    Frame,
    InterruptionFrame,
    MetricsFrame,
    OutputAudioRawFrame,
    OutputTransportMessageUrgentFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStoppedFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import ProcessingMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from pip_gateway.adapters.base import (
    AssistantAdapter,
    Blocked,
    Completed,
    Deferred,
    Failed,
    FollowUp,
    Progress,
    Running,
    Submitted,
    TextDelta,
    UserMessage,
)
from pip_gateway.ids import new_id, new_request_id
from pip_gateway.segmenter import SentenceSegmenter
from pip_gateway.speakable import to_speakable
from pip_gateway.telemetry import events as ev
from pip_gateway.telemetry.store import Telemetry
from pip_gateway.voice import cue
from pip_gateway.voice.names import restore_name
from pip_gateway.voice.words import WordList
from pip_gateway.voice.turn_gate import TurnDecisionFrame

# SegmentedSTTService adds 1.0 s of audio from before VAD fired and 0.5 s of
# trailing silence to each segment (pipecat 1.18 speech_segment_buffer.py,
# stt_service.py). Used to estimate the audio length Whisper processed.
STT_PRE_ROLL_S = 1.0
STT_TRAILING_SILENCE_S = 0.5

# Pipecat's output reports "stopped" at the end of every TTS segment and
# "started" again as the next one plays (base_output.py, TTSStoppedFrame).
# A stop counts only if no start follows within this time. Without it a long
# reply, fully synthesised early, closed its turn after the first sentence
# and could not be interrupted (seen on 14 Dec).
OUTPUT_SETTLE_S = 0.3

UNREACHABLE_NOTICE = "Sorry, I couldn't reach Pip just now. Try again in a moment."
HOLDING_LINE = "Still working on it."


class TurnState(Enum):
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    RESPONDING = "responding"


@dataclass
class Turn:
    turn_id: str
    vad_started_ns: int
    state: TurnState = TurnState.LISTENING
    request_id: str | None = None
    vad_stopped_ns: int | None = None
    reply_done: bool = False
    spoke: bool = False  # reply text (not just the holding line) has been sent to TTS
    first_audio: bool = False
    segments_pushed: int = 0
    segments_synthesised: int = 0  # TTSStoppedFrame arrives once per spoken segment
    first_reply_segment: int = 0  # segments queued before the reply's first one (holding lines)
    last_spoken_ns: int | None = None
    speech_end_ns: int | None = None
    nod_started_ns: int | None = None
    first_text_ns: int | None = None
    outcome: str = "completed"
    parts: list[str] = field(default_factory=list)  # transcripts so far, when the user carried on
    stt_pending: int = 0  # speech segments ended but not yet transcribed
    timers: list[asyncio.Task] = field(default_factory=list)


class VoiceTurnProcessor(FrameProcessor):
    def __init__(
        self,
        *,
        adapter: AssistantAdapter,
        telemetry: Telemetry,
        session_id: str,
        configuration_id: str,
        user_id: str = "toby",
        stt_timeout_s: float = 15.0,
        close_timeout_s: float = 120.0,
        hold_first_s: float = 8.0,
        hold_repeat_s: float = 20.0,
        got_it_cue: bool = False,
        words: WordList | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._adapter = adapter
        self._telemetry = telemetry
        self._session_id = session_id
        self._configuration_id = configuration_id
        self._user_id = user_id
        self._stt_timeout_s = stt_timeout_s
        self._close_timeout_s = close_timeout_s
        self._hold_first_s = hold_first_s
        self._hold_repeat_s = hold_repeat_s
        self._cue = cue.got_it_tone() if got_it_cue else None
        self._words = words or WordList()
        self._assistant_session: str | None = None
        self._listening: Turn | None = None  # the user is speaking, or it is being transcribed
        self._turn: Turn | None = None  # Pip is answering; owns the voice output
        self._reply_tasks: set[asyncio.Task] = set()
        self._output_active = False
        self._output_settle: asyncio.Task | None = None  # a stop waiting to see if the next segment starts
        self._sent_messages: dict[str, int] = {}  # Nod message id -> monotonic ns when submitted
        self._follow_ups: list[FollowUp] = []
        self._follow_up_task: asyncio.Task | None = None
        self._shutting_down = False
        self._ui_state: str | None = None
        self._ui_tasks: set[asyncio.Task] = set()

    @property
    def current_turn(self) -> Turn | None:
        return self._turn or self._listening

    def _emit(self, turn: Turn | None, event_type: str, *, at_ns: int | None = None, **attrs) -> None:
        self._telemetry.emit(
            event_type,
            session_id=self._session_id,
            turn_id=turn.turn_id if turn else None,
            request_id=turn.request_id if turn else None,
            configuration_id=self._configuration_id,
            at_ns=at_ns,
            **attrs,
        )

    # Call page

    async def _send_ui(self, message: dict) -> None:
        await self.push_frame(OutputTransportMessageUrgentFrame(message={"source": "pip-gateway", **message}))

    def _send_ui_soon(self, message: dict) -> None:
        task = self.create_task(self._send_ui(message), name="ui-message")
        self._ui_tasks.add(task)
        task.add_done_callback(self._ui_tasks.discard)

    def _refresh_ui(self) -> None:
        """Send the call state when it changes."""
        listening, turn = self._listening, self._turn
        if listening is not None:
            state = "hearing" if listening.state is TurnState.LISTENING else "transcribing"
        elif turn is not None:
            state = "speaking" if self._audible(turn) else "thinking"
        elif getattr(self._adapter, "pending_work", 0):
            state = "working"  # listening, with an answer still to come
        else:
            state = "listening"
        if state != self._ui_state and not self._shutting_down:
            self._ui_state = state
            self._send_ui_soon({"type": "state", "state": state})

    async def stop_speaking(self) -> None:
        """The Stop button on the call page: silence Pip without saying anything."""
        turn = self._turn
        if turn is not None and self._audible(turn):
            await self.push_frame(InterruptionFrame())
            self._close(turn, "stopped")

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if isinstance(frame, VADUserStartedSpeakingFrame):
            await self._on_speech_started(frame)
        elif isinstance(frame, TurnDecisionFrame):
            self._on_turn_decision(frame)
            return  # internal to the gateway
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            await self._on_speech_stopped(frame)
        elif isinstance(frame, TranscriptionFrame):
            self._on_transcription(frame)
        elif isinstance(frame, MetricsFrame):
            self._on_metrics(frame)
        elif isinstance(frame, BotStartedSpeakingFrame):
            self._on_output_started()
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._on_output_stopped()
        elif isinstance(frame, (EndFrame, CancelFrame)):
            await self._shutdown()

        await self.push_frame(frame, direction)
        self._refresh_ui()

    # Speech and transcription

    async def _on_speech_started(self, frame: VADUserStartedSpeakingFrame) -> None:
        now = time.monotonic_ns()
        if self._listening is not None:
            listening = self._listening
            if listening.state is TurnState.TRANSCRIBING:
                # The user carried on after the turn ended: same turn, one more part to transcribe.
                listening.state = TurnState.LISTENING
                self._emit(listening, ev.TURN_EXTENDED, parts=len(listening.parts) + listening.stt_pending + 1)
            else:
                self._emit(listening, ev.TURN_IGNORED, reason="speech_while_listening")
            return
        # VAD fires `start_secs` after speech really began.
        speech_started_ns = now - int(frame.start_secs * 1e9)
        turn = Turn(turn_id=new_id(), vad_started_ns=now)
        self._listening = turn
        self._emit(turn, ev.SPEECH_STARTED, at_ns=speech_started_ns, vad_start_secs=frame.start_secs)

        responding = self._turn
        if responding is not None and self._audible(responding):
            self._emit(responding, ev.INTERRUPTION_DETECTED, at_ns=speech_started_ns,
                       vad_start_secs=frame.start_secs)
            await self.push_frame(InterruptionFrame())
            self._emit(responding, ev.INTERRUPTION_COMPLETED)
            self._close(responding, "interrupted")
            if (on_interrupted := getattr(self._adapter, "on_interrupted", None)) is not None:
                on_interrupted()
            await self._send_ui({"type": "interrupted", "turn": responding.turn_id})

    def _audible(self, turn: Turn) -> bool:
        """Pip's voice for this turn is playing or queued."""
        if turn.segments_pushed == 0:
            return False
        return self._output_active or turn.segments_synthesised < turn.segments_pushed

    def _on_turn_decision(self, frame: TurnDecisionFrame) -> None:
        self._emit(self._listening, ev.TURN_DECISION, method=frame.method, inference_us=frame.inference_us,
                   silence_us=frame.silence_us, incomplete_verdicts=frame.incomplete_verdicts, blips=frame.blips)

    async def _on_speech_stopped(self, frame: VADUserStoppedSpeakingFrame) -> None:
        turn = self._listening
        if turn is None or turn.state is not TurnState.LISTENING:
            return
        now = time.monotonic_ns()
        turn.vad_stopped_ns = now
        turn.speech_end_ns = now - int(frame.stop_secs * 1e9)
        turn.state = TurnState.TRANSCRIBING
        turn.stt_pending += 1
        self._emit(turn, ev.SPEECH_ENDED, at_ns=now, vad_stop_secs=frame.stop_secs)
        self._emit(turn, ev.TURN_CONFIRMED, at_ns=now, method="vad_stop")
        self._emit(turn, ev.STT_STARTED, at_ns=now)
        turn.timers.append(self.create_task(self._stt_timeout(turn), name="stt-timeout"))
        if self._cue is not None and not (self._turn and self._audible(self._turn)):
            await self.push_frame(OutputAudioRawFrame(audio=self._cue, sample_rate=cue.SAMPLE_RATE, num_channels=1))
            self._emit(turn, ev.CUE_PLAYED)

    def _on_transcription(self, frame: TranscriptionFrame) -> None:
        turn = self._listening
        if turn is None or turn.stt_pending == 0:
            self._emit(None, ev.TURN_IGNORED, reason="transcript_without_turn", char_count=len(frame.text))
            return
        text = self._words.correct(restore_name(frame.text.strip()))
        audio_us = None
        if turn.vad_stopped_ns is not None:
            spoken_s = (turn.vad_stopped_ns - turn.vad_started_ns) / 1e9
            audio_us = int((spoken_s + STT_PRE_ROLL_S + STT_TRAILING_SILENCE_S) * 1e6)
        self._emit(turn, ev.STT_COMPLETED, char_count=len(text), audio_us=audio_us,
                   audio_us_method="estimate: VAD span plus Pipecat pre-roll and trailing silence")
        turn.stt_pending -= 1
        if text:
            turn.parts.append(text)
        if turn.state is TurnState.TRANSCRIBING and turn.stt_pending == 0:
            self._finish_listening(turn)
        # Otherwise the user is still speaking, or a later part is still being transcribed.

    def _finish_listening(self, turn: Turn) -> None:
        text = " ".join(turn.parts)
        if not text:
            self._close(turn, "empty")
            return
        self._send_ui_soon({"type": "transcript", "role": "user", "turn": turn.turn_id, "text": text})
        if self._turn is not None:
            # Pip was still thinking. The new words go to Nod too and this turn takes over the voice.
            self._close(self._turn, "superseded")
        self._listening = None
        turn.state = TurnState.RESPONDING
        turn.request_id = new_request_id()
        self._turn = turn
        task = self.create_task(self._respond(turn, text), name="assistant-reply")
        self._reply_tasks.add(task)
        task.add_done_callback(self._reply_tasks.discard)
        turn.timers.append(self.create_task(self._hold(turn), name="holding-line"))

    def _on_metrics(self, frame: MetricsFrame) -> None:
        for data in frame.data:
            if isinstance(data, ProcessingMetricsData) and "STTService" in data.processor:
                self._emit(self._listening, ev.STT_PROCESSING, processing_us=int(data.value * 1e6),
                           processor=data.processor)

    async def _stt_timeout(self, turn: Turn) -> None:
        await asyncio.sleep(self._stt_timeout_s)
        if self._listening is turn and turn.state is TurnState.TRANSCRIBING and turn.stt_pending:
            self._emit(turn, ev.ERROR_OCCURRED, component="stt", error_type="no_transcript",
                       detail=f"no transcript within {self._stt_timeout_s} s", retryable=True)
            turn.stt_pending = 0
            self._finish_listening(turn)  # with whatever parts did arrive, or closes it as empty

    # Reply

    async def _respond(self, turn: Turn, text: str) -> None:
        segmenter = SentenceSegmenter()
        first_token = False
        try:
            if self._assistant_session is None:
                self._assistant_session = await self._adapter.create_session(self._user_id)
            turn.nod_started_ns = time.monotonic_ns()
            self._emit(turn, ev.NOD_REQUEST_STARTED, adapter=self._adapter.name, char_count=len(text))
            message = UserMessage(text=text, request_id=turn.request_id or new_request_id())
            async for event in self._adapter.respond(self._assistant_session, message):
                match event:
                    case Submitted():
                        self._emit(turn, ev.NOD_REQUEST_SUBMITTED, nod_turn_id=event.assistant_turn_id,
                                   nod_message_id=event.assistant_message_id)
                        self._watch_for_follow_ups(event.assistant_message_id)
                    case Running():
                        self._emit(turn, ev.NOD_TURN_RUNNING)
                    case Progress():
                        self._emit(turn, ev.NOD_PROGRESS, kind=event.kind)
                    case TextDelta():
                        if turn.first_text_ns is None:
                            turn.first_text_ns = time.monotonic_ns()
                        if event.source == "stream" and not first_token:
                            first_token = True
                            self._emit(turn, ev.NOD_FIRST_TOKEN)
                        for sentence in segmenter.push(event.text):
                            await self._speak(turn, sentence)
                    case Completed():
                        for sentence in segmenter.flush():
                            await self._speak(turn, sentence)
                        self._emit(turn, ev.NOD_COMPLETED, streamed=event.streamed, delta_count=event.delta_count,
                                   tool_steps=event.tool_steps, char_count=event.char_count)
                    case Blocked():
                        turn.outcome = "blocked"
                        self._emit(turn, ev.NOD_REQUEST_BLOCKED, reason=event.reason)
                        await self._speak(turn, event.spoken_notice)
                    case Deferred():
                        turn.outcome = "deferred"
                        self._emit(turn, ev.NOD_DEFERRED, waited_us=int(event.waited_s * 1e6))
                        await self._speak(turn, event.spoken_notice)
                    case Failed():
                        turn.outcome = "failed"
                        self._emit(turn, ev.ERROR_OCCURRED, component="nod", error_type=event.code,
                                   detail=event.detail, retryable=event.retryable)
                        await self._speak(turn, event.spoken_notice)
        except asyncio.CancelledError:
            turn.outcome = "abandoned"
            raise
        except Exception as exc:  # the turn must end cleanly whatever the adapter does
            turn.outcome = "failed"
            self._emit(turn, ev.ERROR_OCCURRED, component="nod", error_type=type(exc).__name__,
                       detail=str(exc)[:500], retryable=False)
            await self._speak(turn, UNREACHABLE_NOTICE)
        finally:
            turn.reply_done = True
            self._close_if_quiet(turn)

    async def _speak(self, turn: Turn, text: str, *, holding: bool = False) -> None:
        if self._turn is not turn:
            return  # interrupted or superseded: the rest stays in the chat
        speakable = to_speakable(text)
        if not speakable:
            return
        if not holding and not turn.spoke:
            turn.spoke = True
            turn.first_reply_segment = turn.segments_pushed
            self._emit(turn, ev.TTS_STARTED)
        turn.segments_pushed += 1
        turn.last_spoken_ns = time.monotonic_ns()
        await self.push_frame(TTSSpeakFrame(speakable, append_to_context=False))
        await self._send_ui({"type": "transcript", "role": "gateway" if holding else "pip", "turn": turn.turn_id,
                             "text": speakable, "follow_up": turn.outcome == "follow_up"})
        self._refresh_ui()

    async def _hold(self, turn: Turn) -> None:
        """Say the holding line when Pip has been silent for a while.

        First after `hold_first_s` with nothing spoken, then whenever nothing
        has been spoken for `hold_repeat_s`. Kept out of the reply timings, and
        never said over the user.
        """
        started_ns = time.monotonic_ns()
        while self._turn is turn and not turn.reply_done:
            limit = self._hold_repeat_s if turn.last_spoken_ns else self._hold_first_s
            quiet_s = (time.monotonic_ns() - (turn.last_spoken_ns or started_ns)) / 1e9
            if quiet_s >= limit and self._listening is None:
                self._emit(turn, ev.HOLDING_SPOKEN, waited_us=int((time.monotonic_ns() - started_ns) / 1e3))
                await self._speak(turn, HOLDING_LINE, holding=True)
                continue
            await asyncio.sleep(0.25 if quiet_s >= limit else limit - quiet_s)  # 0.25: waiting for the user

    # Follow-ups

    def _watch_for_follow_ups(self, message_id: str | None) -> None:
        if message_id is not None:
            self._sent_messages[message_id] = time.monotonic_ns()
        if self._follow_up_task is None:
            self._follow_up_task = self.create_task(self._follow_up_loop(), name="follow-ups")

    async def _follow_up_loop(self) -> None:
        # The adapter reads the dict's keys as a live set of message ids.
        async for follow_up in self._adapter.follow_ups(self._sent_messages.keys()):
            self._follow_ups.append(follow_up)
            await self._speak_follow_ups()

    async def _speak_follow_ups(self) -> None:
        if self._turn is not None or self._listening is not None or not self._follow_ups or self._shutting_down:
            return
        follow_up = self._follow_ups.pop(0)
        turn = Turn(turn_id=new_id(), vad_started_ns=time.monotonic_ns(), state=TurnState.RESPONDING,
                    outcome="follow_up")
        self._turn = turn
        sent_ns = self._sent_messages.get(follow_up.reply_to_message_id)
        self._emit(turn, ev.NOD_FOLLOW_UP, nod_message_id=follow_up.assistant_message_id,
                   reply_to_message_id=follow_up.reply_to_message_id,
                   since_submitted_us=int((time.monotonic_ns() - sent_ns) / 1e3) if sent_ns else None,
                   char_count=len(follow_up.text))
        try:
            segmenter = SentenceSegmenter()
            for sentence in [*segmenter.push(follow_up.text), *segmenter.flush()]:
                await self._speak(turn, sentence)
        finally:
            turn.reply_done = True
            self._close_if_quiet(turn)

    # Output and turn closing

    def on_tts_audio(self) -> None:
        """Called by `TtsAudioObserver` for each synthesised audio frame."""
        turn = self._turn
        # TTS works through segments in order, so audio after the holding
        # lines have finished belongs to the reply.
        if (turn is not None and turn.spoke and not turn.first_audio
                and turn.segments_synthesised >= turn.first_reply_segment):
            turn.first_audio = True
            self._emit(turn, ev.TTS_FIRST_AUDIO)
            self._send_ui_soon({"type": "timing", "turn": turn.turn_id, **self._timings(turn)})

    @staticmethod
    def _timings(turn: Turn) -> dict:
        """Rough per-turn milliseconds for developer mode. The stored telemetry is the reference."""
        now = time.monotonic_ns()

        def ms(start: int | None, end: int | None) -> int | None:
            return None if start is None or end is None else round((end - start) / 1e6)

        return {
            "speech_end_to_audio_ms": ms(turn.speech_end_ns, now),
            "transcribe_ms": ms(turn.vad_stopped_ns, turn.nod_started_ns),
            "pip_first_text_ms": ms(turn.nod_started_ns, turn.first_text_ns),
        }

    def on_tts_stopped(self) -> None:
        turn = self._turn
        if turn is None or turn.segments_synthesised >= turn.segments_pushed:
            return  # nothing queued for this turn (a late stop from an interrupted one)
        turn.segments_synthesised += 1
        if turn.spoke and turn.reply_done and turn.segments_synthesised >= turn.segments_pushed:
            self._emit(turn, ev.TTS_COMPLETED, segments=turn.segments_pushed)

    def _on_output_started(self) -> None:
        if self._output_settle is not None and not self._output_settle.done():
            self._output_settle.cancel()  # the next segment: still the same stretch of speech
            self._output_settle = None
            return
        self._output_active = True
        if self._turn is not None and self._turn.spoke:
            self._emit(self._turn, ev.AUDIO_OUTPUT_STARTED)

    def _on_output_stopped(self) -> None:
        if not self._output_active or self._shutting_down:
            return
        if self._output_settle is None or self._output_settle.done():
            self._output_settle = self.create_task(self._settle_output(), name="output-settle")

    async def _settle_output(self) -> None:
        await asyncio.sleep(OUTPUT_SETTLE_S)
        self._output_settle = None
        self._on_output_quiet()
        self._refresh_ui()

    def _on_output_quiet(self) -> None:
        self._output_active = False
        turn = self._turn
        if turn is None or turn.segments_pushed == 0:
            return
        if turn.spoke:
            self._emit(turn, ev.AUDIO_OUTPUT_STOPPED)
        self._close_if_quiet(turn)

    def _close_if_quiet(self, turn: Turn) -> None:
        if self._turn is not turn or not turn.reply_done:
            return
        if turn.segments_pushed == 0:
            self._close(turn, turn.outcome)
        elif turn.segments_synthesised >= turn.segments_pushed and not self._output_active:
            self._close(turn, turn.outcome)
        else:
            # Normally closed by the output going quiet; this is a backstop.
            turn.timers.append(self.create_task(self._close_later(turn), name="turn-close-backstop"))

    async def _close_later(self, turn: Turn) -> None:
        await asyncio.sleep(self._close_timeout_s)
        if self._turn is turn:
            self._close(turn, turn.outcome)

    def _close(self, turn: Turn, outcome: str) -> None:
        if self._turn is turn:
            self._turn = None
        elif self._listening is turn:
            self._listening = None
        else:
            return
        self._emit(turn, ev.TURN_CLOSED, outcome=outcome)
        self._refresh_ui()
        current = asyncio.current_task()
        for timer in turn.timers:
            if timer is not current:
                timer.cancel()
        if self._follow_ups and not self._shutting_down:
            self.create_task(self._speak_follow_ups(), name="follow-up")

    async def _shutdown(self) -> None:
        self._shutting_down = True
        for task in list(self._ui_tasks):
            task.cancel()
        if self._output_settle is not None and not self._output_settle.done():
            self._output_settle.cancel()
        if self._follow_up_task is not None and not self._follow_up_task.done():
            await self.cancel_task(self._follow_up_task)
        for task in list(self._reply_tasks):
            if not task.done():
                await self.cancel_task(task)
        for turn in (self._turn, self._listening):
            if turn is not None:
                self._close(turn, "abandoned")


class TtsAudioObserver(BaseObserver):
    """Reports synthesised audio leaving the TTS service to the turn processor."""

    def __init__(self, tts: FrameProcessor, turns: VoiceTurnProcessor) -> None:
        super().__init__()
        self._tts = tts
        self._turns = turns

    async def on_push_frame(self, data: FramePushed) -> None:
        if data.source is not self._tts:
            return
        if isinstance(data.frame, TTSAudioRawFrame):
            self._turns.on_tts_audio()
        elif isinstance(data.frame, TTSStoppedFrame):
            self._turns.on_tts_stopped()
