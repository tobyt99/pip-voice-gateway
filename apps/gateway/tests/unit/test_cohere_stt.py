import numpy as np
from pipecat.frames.frames import TranscriptionFrame

from pip_gateway.voice import cohere_stt


class FakeTranscriber:
    def __init__(self, text):
        self.text = text
        self.seen = []

    def transcribe(self, audio):
        self.seen.append(audio)
        return self.text


async def frames_for(text, monkeypatch):
    fake = FakeTranscriber(text)
    monkeypatch.setattr(cohere_stt, "load_cohere", lambda model_id, threads: fake)
    service = cohere_stt.CohereSTTService(model_id="test", threads=1)
    pcm = (np.sin(np.arange(16000) / 10) * 8000).astype(np.int16).tobytes()
    frames = [f async for f in service.run_stt(pcm)]
    return frames, fake


async def test_a_segment_becomes_one_transcript(monkeypatch):
    frames, fake = await frames_for("  What's on tomorrow?  ", monkeypatch)
    assert [f.text for f in frames if isinstance(f, TranscriptionFrame)] == ["What's on tomorrow?"]
    (audio,) = fake.seen
    assert audio.dtype == np.float32 and len(audio) == 16000 and abs(audio).max() <= 1.0


async def test_silence_gives_no_transcript(monkeypatch):
    frames, _ = await frames_for("   ", monkeypatch)
    assert not [f for f in frames if isinstance(f, TranscriptionFrame)]


def test_segments_arrive_as_raw_16khz_pcm(monkeypatch):
    monkeypatch.setattr(cohere_stt, "load_cohere", lambda model_id, threads: FakeTranscriber(""))
    service = cohere_stt.CohereSTTService(model_id="test")
    assert service.wants_wav_segments is False and service.segment_sample_rate == 16000
