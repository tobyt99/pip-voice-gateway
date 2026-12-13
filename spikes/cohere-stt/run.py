"""Cohere Transcribe 2 on the host and through OpenRouter (Phase 2b).

Same 23 clips and three conditions as spikes/stt-accuracy, so the numbers
line up with the faster-whisper results. Runs in a throwaway container with
CPU-only PyTorch and Transformers (the route on Cohere's model cards):

    docker run --rm -i -e OPENROUTER_API_KEY -e HF_HOME=/hf -v pvg-spike-hf:/hf -v pvg-data:/data \
      python:3.12.16-slim-bookworm sh -c '
        pip install -q torch --index-url https://download.pytorch.org/whl/cpu &&
        pip install -q "transformers[audio]>=5.27.0" soxr numpy httpx &&
        python - ' < spikes/cohere-stt/run.py
"""

import base64
import glob
import io
import os
import re
import statistics
import sys
import time
import wave
from pathlib import Path

import httpx
import numpy as np
import soxr

PROMPTS = Path("/data/fixtures/latency/prompts.txt").read_text().splitlines()
REFERENCES = {f"q{n:02d}.wav": text for n, text in enumerate(PROMPTS, start=1)}
REFERENCES.update({
    "jfk.wav": "And so my fellow Americans, ask not what your country can do for you, ask what you can do for your country.",
    "ls-1272-128104-0000.wav": "Mister Quilter is the apostle of the middle classes and we are glad to welcome his gospel.",
    "ls-1272-128104-0001.wav": "Nor is Mister Quilter's manner less interesting than his matter.",
})
NUMBERS = {"7": "seven", "8": "eight", "2": "two", "5": "five"}
CONDITIONS = ("clean", "noise", "narrowband")


def load(path: str) -> np.ndarray:
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def degrade(audio: np.ndarray, condition: str, rng: np.random.Generator) -> np.ndarray:
    if condition == "noise":
        level = np.sqrt(np.mean(audio ** 2)) / 18
        return (audio + rng.normal(0, level, audio.shape)).astype(np.float32)
    if condition == "narrowband":
        back = soxr.resample(soxr.resample(audio, 16000, 8000), 8000, 16000)
        level = np.sqrt(np.mean(back ** 2)) / 30
        return (back + rng.normal(0, level, back.shape)).astype(np.float32)
    return audio


def words(text: str) -> list[str]:
    text = text.lower().replace("mr.", "mister").replace("mr ", "mister ")
    return [NUMBERS.get(t, t) for t in re.findall(r"[a-z0-9']+", text)]


def wer(reference: str, hypothesis: str) -> tuple[int, int]:
    r, h = words(reference), words(hypothesis)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)


def to_wav(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def run(name: str, transcribe, audio: dict[str, np.ndarray]) -> None:
    transcribe(audio["q01.wav"])  # warm-up
    for condition in CONDITIONS:
        rng = np.random.default_rng(7)
        errors = total = 0
        times, misses = [], []
        for clip, pcm in audio.items():
            x = degrade(pcm, condition, rng)
            t = time.monotonic()
            try:
                text = transcribe(x)
            except Exception as exc:
                print(f"  {name} {clip}: {type(exc).__name__}: {str(exc)[:150]}", flush=True)
                continue
            times.append(time.monotonic() - t)
            e, n = wer(REFERENCES[clip], text)
            errors += e
            total += n
            if e:
                misses.append(f"{clip}: {text.strip()!r}")
        if times:
            print(f"{name} | {condition} | {100 * errors / total:.1f}% | {statistics.median(times):.2f} | "
                  f"{max(times):.2f} | n={len(times)}", flush=True)
        for m in misses[:4]:
            print(f"    miss {m}", flush=True)


def openrouter(audio: dict[str, np.ndarray]) -> None:
    key = os.environ["OPENROUTER_API_KEY"]
    client = httpx.Client(timeout=30)

    def transcribe(x: np.ndarray) -> str:
        body = {"model": "cohere/transcribe-2", "language": "en",
                "input_audio": {"data": base64.b64encode(to_wav(x)).decode(), "format": "wav"}}
        resp = client.post("https://openrouter.ai/api/v1/audio/transcriptions", json=body,
                           headers={"Authorization": f"Bearer {key}"})
        resp.raise_for_status()
        return resp.json()["text"]

    run("transcribe-2 via OpenRouter", transcribe, audio)


def local(model_id: str, audio: dict[str, np.ndarray]) -> None:
    import torch
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    torch.set_num_threads(4)
    t0 = time.monotonic()
    processor = AutoProcessor.from_pretrained(model_id)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(model_id, dtype=torch.float32)
    model.eval()
    print(f"{model_id}: loaded in {time.monotonic() - t0:.1f} s", flush=True)

    def transcribe(x: np.ndarray) -> str:
        inputs = processor.apply_transcription_request(x, language="en").to(model.device, dtype=model.dtype)
        with torch.inference_mode():
            outputs = model.generate(**inputs)
        return processor.decode(outputs, skip_special_tokens=True, audio_chunk_index=inputs["audio_chunk_index"])[0]

    run(model_id.split("/")[-1] + " on host CPU", transcribe, audio)
    del model


def main() -> None:
    clips = sorted(glob.glob("/data/fixtures/latency/clips/*.wav")) + sorted(glob.glob("/data/fixtures/audio/*.wav"))
    audio = {Path(c).name: load(c) for c in clips}
    print(f"{len(audio)} clips; columns: model | condition | WER | median s per clip | max s", flush=True)
    for step in ((lambda: openrouter(audio)) if os.environ.get("COHERE_VIA_OPENROUTER") else (lambda: None),
                 lambda: local("CohereLabs/cohere-transcribe-2.0-nano", audio),
                 lambda: local("CohereLabs/cohere-transcribe-2.0", audio)):
        try:
            step()
        except Exception as exc:
            print(f"step failed: {type(exc).__name__}: {str(exc)[:300]}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
