"""Run recorded WAV files through the real speech pipeline, without a browser.

Usage: python -m pip_gateway.voice.offline OUT_DIR clip1.wav [clip2.wav ...]

Each clip is fed in 20 ms chunks at real-time pace, followed by silence so
VAD ends the turn. Turns are recorded in the telemetry database as usual,
and Pip's synthesised replies are written to OUT_DIR for listening.
"""

import asyncio
import sys
import time
import wave
from pathlib import Path

import numpy as np
import soxr
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    TTSAudioRawFrame,
    TTSStoppedFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.workers.runner import WorkerRunner

from pip_gateway.adapters.mock import MockAdapter
from pip_gateway.config import Settings
from pip_gateway.ids import new_id
from pip_gateway.telemetry import events as ev
from pip_gateway.telemetry.store import Telemetry
from pip_gateway.voice.services import make_stt, make_tts, make_turn_gate, make_vad
from pip_gateway.voice.turn_processor import TtsAudioObserver, VoiceTurnProcessor

SAMPLE_RATE = 16_000
CHUNK_MS = 20
TRAILING_SILENCE_S = 2.0


class OfflineAudioSink(FrameProcessor):
    """Stands in for the output transport: collects audio, reports speaking."""

    def __init__(self, out_dir: Path, **kwargs) -> None:
        super().__init__(**kwargs)
        self._out_dir = out_dir
        self._speaking = False
        self._audio = bytearray()
        self._sample_rate = 24_000
        self._count = 0

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, TTSAudioRawFrame):
            if not self._speaking:
                self._speaking = True
                await self.push_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
            self._audio.extend(frame.audio)
            self._sample_rate = frame.sample_rate
            return
        if isinstance(frame, TTSStoppedFrame) and self._speaking:
            self._speaking = False
            self._save()
            await self.push_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
        await self.push_frame(frame, direction)

    def _save(self) -> None:
        self._count += 1
        path = self._out_dir / f"reply-{self._count:02d}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self._sample_rate)
            w.writeframes(bytes(self._audio))
        self._audio.clear()


def load_pcm16(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    if width != 2:
        raise ValueError(f"{path}: expected 16-bit PCM")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1).astype(np.int16)
    if rate != SAMPLE_RATE:
        data = soxr.resample(data, rate, SAMPLE_RATE).astype(np.int16)
    return data.tobytes()


async def feed(worker: PipelineWorker, pcm: bytes) -> None:
    step = SAMPLE_RATE * 2 * CHUNK_MS // 1000
    silence = bytes(int(SAMPLE_RATE * 2 * TRAILING_SILENCE_S))
    start = time.monotonic()
    for i, offset in enumerate(range(0, len(pcm + silence), step)):
        chunk = (pcm + silence)[offset:offset + step]
        await worker.queue_frame(InputAudioRawFrame(audio=chunk, sample_rate=SAMPLE_RATE, num_channels=1))
        # Real-time pacing, so VAD and timings behave as they would live.
        delay = start + (i + 1) * CHUNK_MS / 1000 - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)


async def run(out_dir: Path, clips: list[Path], settings: Settings) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    telemetry = Telemetry(settings.db_path)
    await telemetry.start()
    adapter = MockAdapter(streaming=False, first_token_delay_s=0.0)
    session_id = new_id()
    config_id = telemetry.register_configuration(
        settings.snapshot(transport="offline-wav", adapter_name=adapter.name, adapter_version=adapter.version,
                          nod_streaming=adapter.capabilities.streaming)
    )

    tts = make_tts(settings)
    turns = VoiceTurnProcessor(adapter=adapter, telemetry=telemetry, session_id=session_id,
                               configuration_id=config_id)
    gate = make_turn_gate(settings)
    pipeline = Pipeline([make_vad(settings), *([gate] if gate else []), make_stt(settings), turns, tts,
                         OfflineAudioSink(out_dir)])
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(audio_in_sample_rate=SAMPLE_RATE, enable_metrics=True),
        observers=[TtsAudioObserver(tts, turns)],
        idle_timeout_secs=None,
        enable_rtvi=False,
    )
    started = asyncio.Event()

    @worker.event_handler("on_pipeline_started")
    async def _started(_worker, _frame):
        started.set()

    async def drive() -> None:
        await started.wait()
        telemetry.emit(ev.SESSION_STARTED, session_id=session_id, configuration_id=config_id, transport="offline-wav")
        for clip in clips:
            await feed(worker, load_pcm16(clip))
            deadline = time.monotonic() + 60
            while turns.current_turn is not None and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
        telemetry.emit(ev.SESSION_ENDED, session_id=session_id, outcome="completed")
        await worker.stop_when_done()

    await asyncio.gather(WorkerRunner(handle_sigint=False).run(worker), drive())
    await telemetry.stop()
    return session_id


def main() -> None:
    out_dir, *clips = sys.argv[1:]
    session_id = asyncio.run(run(Path(out_dir), [Path(c) for c in clips], Settings.from_env()))
    print(f"session {session_id}")


if __name__ == "__main__":
    main()
