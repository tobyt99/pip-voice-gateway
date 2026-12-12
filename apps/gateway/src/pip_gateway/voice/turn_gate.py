"""Decide when the user has finished speaking, between VAD and speech-to-text.

Silero reports a pause after a short silence (0.2 s with smart turn). The
smart-turn model then judges from the audio whether the user has finished.
If so, the pause is passed on and Whisper transcribes at once. If not, the
gate holds the pause back and waits: either the user carries on (the turn
continues as one segment) or the analyser's own silence limit ends the turn.

Speech-to-text only ever sees one start and one stop per user turn, so a
mid-sentence pause never splits an utterance in two.
"""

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
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


@dataclass
class TurnDecisionFrame(SystemFrame):
    """How the end of a user turn was decided. Sent just before the stop frame."""

    method: str  # "model": smart turn said complete; "silence": the silence limit ran out
    inference_us: int | None
    silence_us: int  # silence between the end of speech and the decision
    incomplete_verdicts: int  # pauses the model judged unfinished in this turn


class SmartTurnGate(FrameProcessor):
    def __init__(self, analyzer: BaseTurnAnalyzer, **kwargs) -> None:
        super().__init__(**kwargs)
        self._analyzer = analyzer
        self._in_turn = False
        self._in_speech = False
        self._silence_started_ns: int | None = None
        self._last_inference_us: int | None = None
        self._incomplete = 0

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
            self._silence_started_ns = None
            if self._in_turn:
                return  # the user carried on after a pause: same turn
            self._in_turn = True
            self._incomplete = 0
            self._last_inference_us = None
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, VADUserStoppedSpeakingFrame):
            self._in_speech = False
            self._silence_started_ns = time.monotonic_ns() - int(frame.stop_secs * 1e9)
            if not self._in_turn:
                return
            started = time.monotonic_ns()
            state, _ = await self._analyzer.analyze_end_of_turn()
            self._last_inference_us = (time.monotonic_ns() - started) // 1000
            if state == EndOfTurnState.COMPLETE:
                await self._end_turn("model")
            else:
                self._incomplete += 1
            return

        await self.push_frame(frame, direction)

    async def _end_turn(self, method: str) -> None:
        if not self._in_turn:
            return
        self._in_turn = False
        self._analyzer.clear()
        now = time.monotonic_ns()
        silence_ns = now - self._silence_started_ns if self._silence_started_ns else 0
        await self.push_frame(TurnDecisionFrame(
            method=method,
            inference_us=self._last_inference_us,
            silence_us=silence_ns // 1000,
            incomplete_verdicts=self._incomplete,
        ))
        # stop_secs carries the real silence waited, so speech end = now - stop_secs.
        await self.push_frame(VADUserStoppedSpeakingFrame(stop_secs=silence_ns / 1e9))
