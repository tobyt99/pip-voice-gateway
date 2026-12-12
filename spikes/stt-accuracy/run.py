"""Speech-to-text accuracy and speed on the host (Phase 2b).

Transcribes clips with known text using several faster-whisper models, in
three conditions (clean, light noise, 8 kHz narrowband like a Bluetooth
headset mic), and reports word error rate and time per clip. Runs in the
gateway image:

    docker run --rm -i -v pvg-models:/models -v pvg-data:/data pvg-gateway:dev python - < spikes/stt-accuracy/run.py
"""

import glob
import re
import statistics
import time
import wave
from pathlib import Path

import numpy as np
import soxr
from faster_whisper import WhisperModel

MODELS = ["base", "base.en", "small.en", "distil-small.en", "distil-medium.en", "large-v3-turbo"]
BEAMS = {"base": [5, 1], "small.en": [5, 1]}  # default beam is 5 (what Pipecat uses); 1 is faster
PROMPTS = Path("/data/fixtures/latency/prompts.txt").read_text().splitlines()
REFERENCES = {f"q{n:02d}.wav": text for n, text in enumerate(PROMPTS, start=1)}
REFERENCES.update({
    "jfk.wav": "And so my fellow Americans, ask not what your country can do for you, ask what you can do for your country.",
    "ls-1272-128104-0000.wav": "Mister Quilter is the apostle of the middle classes and we are glad to welcome his gospel.",
    "ls-1272-128104-0001.wav": "Nor is Mister Quilter's manner less interesting than his matter.",
})
NUMBERS = {"7": "seven", "8": "eight", "2": "two", "5": "five"}


def load(path: str) -> np.ndarray:
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def degrade(audio: np.ndarray, condition: str, rng: np.random.Generator) -> np.ndarray:
    if condition == "noise":  # light room noise, about 25 dB below speech
        level = np.sqrt(np.mean(audio ** 2)) / 18
        return (audio + rng.normal(0, level, audio.shape)).astype(np.float32)
    if condition == "narrowband":  # 8 kHz round trip plus a little noise
        low = soxr.resample(audio, 16000, 8000)
        back = soxr.resample(low, 8000, 16000)
        level = np.sqrt(np.mean(back ** 2)) / 30
        return (back + rng.normal(0, level, back.shape)).astype(np.float32)
    return audio


def words(text: str) -> list[str]:
    text = text.lower().replace("mr.", "mister").replace("mr ", "mister ")
    tokens = re.findall(r"[a-z0-9']+", text)
    return [NUMBERS.get(t, t) for t in tokens]


def wer(reference: str, hypothesis: str) -> tuple[int, int]:
    r, h = words(reference), words(hypothesis)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)


def main() -> None:
    clips = sorted(glob.glob("/data/fixtures/latency/clips/*.wav")) + sorted(glob.glob("/data/fixtures/audio/*.wav"))
    audio = {Path(c).name: load(c) for c in clips}
    print(f"{len(audio)} clips, {sum(len(a) for a in audio.values()) / 16000:.0f} s of audio")
    print("model | beam | condition | WER | median s per clip | max s | load s")
    for name in MODELS:
        t0 = time.monotonic()
        model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=4, download_root="/models/whisper")
        load_s = time.monotonic() - t0
        model.transcribe(audio["q01.wav"], language="en")  # warm-up
        for beam in BEAMS.get(name, [5]):
            for condition in ("clean", "noise", "narrowband"):
                rng = np.random.default_rng(7)
                errors = total = 0
                times = []
                for clip, pcm in audio.items():
                    x = degrade(pcm, condition, rng)
                    t = time.monotonic()
                    segments, _ = model.transcribe(x, language="en", beam_size=beam)
                    text = "".join(s.text for s in segments)
                    times.append(time.monotonic() - t)
                    e, n = wer(REFERENCES[clip], text)
                    errors += e
                    total += n
                print(f"{name} | {beam} | {condition} | {100 * errors / total:.1f}% | "
                      f"{statistics.median(times):.2f} | {max(times):.2f} | {load_s:.1f}", flush=True)
        del model


if __name__ == "__main__":
    main()
