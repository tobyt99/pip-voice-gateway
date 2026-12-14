"""Decide when the user has finished speaking, between VAD and speech-to-text.

Silero reports a pause after a short silence (0.2 s with smart turn). The
smart-turn model then judges from the audio whether the user has finished.
If so, the pause is passed on and Whisper transcribes at once. If not, the
gate holds the pause back and waits for the user to carry on.

Waiting is bounded, because a noisy microphone (seen with AirPods on 12 Dec)
can fool Silero into brief "speech" that would otherwise keep a turn open
for half a minute:

- after an "unfinished" verdict the turn ends after `pause_limit_s` unless
  the user really carries on;
- carrying on means speech lasting at least `resume_confirm_s`; shorter
  blips do not count;
- after `max_unfinished` "unfinished" verdicts the next pause ends the turn;
- the analyser's own silence limit still applies.

Speech-to-text only ever sees one start and one stop per user turn, so a
mid-sentence pause never splits an utterance in two.
"""

import asyncio
import time
from dataclasses import dataclass

from pipecat.audio.turn.base_turn_analyzer import BaseTurnAnalyzer, EndOfTurnState
from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    SystemFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor, FrameProcessorSetup


@dataclass
class TurnDecisionFrame(SystemFrame):
    """How the end of a user turn was decided. Sent just before the stop frame."""

    # "model": smart turn said complete; "pause_limit": unfinished, but the user did not carry on;
    # "verdict_limit": too many unfinished verdicts; "silence": the analyser's silence limit ran out
    method: str
    inference_us: int | None
    silence_us: int  # silence between the end of real speech and the decision
    incomplete_verdicts: int  # pauses the model judged unfinished in this turn
    blips: int = 0  # brief detections that did not count as carrying on


class SmartTurnGate(FrameProcessor):
    def __init__(
        self,
        analyzer: BaseTurnAnalyzer,
        *,
        pause_limit_s: float = 1.5,  # 1.0 split Toby's sentences on 14 Dec
        resume_confirm_s: float = 0.5,
        max_unfinished: int = 3,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._analyzer = analyzer
        self._pause_limit_s = pause_limit_s
        self._resume_confirm_s = resume_confirm_s
        self._max_unfinished = max_unfinished
        self._in_turn = False
        self._in_speech = False
        self._speech_started_ns = 0
        self._speech_ended_ns: int | None = None  # end of the last real (not blip) speech
        self._last_inference_us: int | None = None
        self._incomplete = 0
        self._blips = 0
        self._resumed = True  # the current speech counts (first segment, or confirmed)
        self._deadline: asyncio.Task | None = None
        self._confirm: asyncio.Task | None = None

    async def setup(self, setup: FrameProcessorSetup) -> None:
        await super().setup(setup)
        # Pipecat's own turn handling does this; without it the analyser's
        # rate stays 0 and every quiet frame in a turn divides by zero.
        self._analyzer.set_sample_rate(setup.audio_in_sample_rate)

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if isinstance(frame, InputAudioRawFrame):
            await self.push_frame(frame, direction)
            if self._in_turn and self._analyzer.append_audio(frame.audio, self._in_speech) \
                    == EndOfTurnState.COMPLETE:
                await self._end_turn("silence")
            return

        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._in_speech = True
            self._speech_started_ns = time.monotonic_ns()
            if self._in_turn:
                # Maybe the user carried on, maybe a blip: it counts once it lasts.
                self._resumed = False
                self._cancel(self._confirm)
                self._confirm = self.create_task(self._confirm_resume(), name="turn-gate-confirm")
                return
            self._in_turn = True
            self._resumed = True
            self._incomplete = 0
            self._blips = 0
            self._last_inference_us = None
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, VADUserStoppedSpeakingFrame):
            self._in_speech = False
            self._cancel(self._confirm)
            if not self._in_turn:
                return
            if self._resumed:
                self._speech_ended_ns = time.monotonic_ns() - int(frame.stop_secs * 1e9)
            else:
                self._blips += 1
            started = time.monotonic_ns()
            state, _ = await self._analyzer.analyze_end_of_turn()
            self._last_inference_us = (time.monotonic_ns() - started) // 1000
            if state == EndOfTurnState.COMPLETE:
                await self._end_turn("model")
                return
            self._incomplete += 1
            if self._incomplete >= self._max_unfinished:
                await self._end_turn("verdict_limit")
            elif self._deadline is None:
                self._deadline = self.create_task(self._pause_deadline(), name="turn-gate-deadline")
            return

        await self.push_frame(frame, direction)

    async def _confirm_resume(self) -> None:
        await asyncio.sleep(self._resume_confirm_s)
        if self._in_speech and self._in_turn:
            self._resumed = True
            self._cancel(self._deadline)
            self._deadline = None

    async def _pause_deadline(self) -> None:
        await asyncio.sleep(self._pause_limit_s)
        self._deadline = None
        await self._end_turn("pause_limit")

    def _cancel(self, task: asyncio.Task | None) -> None:
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()

    async def _end_turn(self, method: str) -> None:
        if not self._in_turn:
            return
        self._in_turn = False
        self._cancel(self._deadline)
        self._cancel(self._confirm)
        self._deadline = self._confirm = None
        self._analyzer.clear()
        now = time.monotonic_ns()
        silence_ns = now - self._speech_ended_ns if self._speech_ended_ns else 0
        await self.push_frame(TurnDecisionFrame(
            method=method,
            inference_us=self._last_inference_us,
            silence_us=silence_ns // 1000,
            incomplete_verdicts=self._incomplete,
            blips=self._blips,
        ))
        # stop_secs carries the silence since real speech ended, so speech end = now - stop_secs.
        await self.push_frame(VADUserStoppedSpeakingFrame(stop_secs=silence_ns / 1e9))
