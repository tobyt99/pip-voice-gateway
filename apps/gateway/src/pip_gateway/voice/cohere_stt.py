"""Cohere Transcribe 2 speech-to-text, run locally on the CPU (Phase 2b).

Nano (450M) measured 0.31 s per clip on the host, as accurate as Whisper
small.en and faster than base.en (docs/phase-2/stt-accuracy.md). Pipecat
1.18 has no service for it, so this wraps the Transformers model in a
`SegmentedSTTService`: one segment per user turn, raw 16 kHz PCM in, one
transcript out. The model loads once per process and is shared by calls.
"""

import asyncio
import threading
from collections.abc import AsyncGenerator

import numpy as np
from pipecat.frames.frames import Frame, TranscriptionFrame
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601

SAMPLE_RATE = 16_000

_models: dict[tuple[str, int], "CohereTranscriber"] = {}


class CohereTranscriber:
    def __init__(self, model_id: str, threads: int) -> None:
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

        torch.set_num_threads(threads)
        self._torch = torch
        self._processor = AutoProcessor.from_pretrained(model_id)
        # float32: the host's 2018 i5 has no fast bfloat16.
        self._model = AutoModelForSpeechSeq2Seq.from_pretrained(model_id, dtype=torch.float32).eval()
        self._lock = threading.Lock()

    def transcribe(self, audio: np.ndarray) -> str:
        with self._lock, self._torch.inference_mode():
            inputs = self._processor.apply_transcription_request(audio, language="en").to(
                self._model.device, dtype=self._model.dtype)
            outputs = self._model.generate(**inputs)
            return self._processor.decode(outputs, skip_special_tokens=True,
                                          audio_chunk_index=inputs["audio_chunk_index"])[0]


def load_cohere(model_id: str, threads: int) -> CohereTranscriber:
    key = (model_id, threads)
    if key not in _models:
        _models[key] = CohereTranscriber(model_id, threads)
    return _models[key]


class CohereSTTService(SegmentedSTTService):
    def __init__(self, *, model_id: str, threads: int = 4, **kwargs) -> None:
        super().__init__(**kwargs)
        self._transcriber = load_cohere(model_id, threads)

    @property
    def wants_wav_segments(self) -> bool:
        """Receive segments as raw 16-bit PCM."""
        return False

    @property
    def segment_sample_rate(self) -> int:
        return SAMPLE_RATE

    def can_generate_metrics(self) -> bool:
        return True

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        await self.start_processing_metrics()
        pcm = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        text = (await asyncio.to_thread(self._transcriber.transcribe, pcm)).strip()
        await self.stop_processing_metrics()
        if text:
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601(), Language.EN)
