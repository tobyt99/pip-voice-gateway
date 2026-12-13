"""Voice samples for the voice picker (Phase 2, step 3).

Synthesises the same text with every English Piper voice, British and
American (from Piper's own catalogue; first three speakers of multi-speaker
voices), and every English Kokoro voice, times them on the host,
and writes WAVs plus index.json to OUT_DIR for the gateway's /voices page.

Runs in a throwaway container from the gateway image, with kokoro-onnx added:

    docker run --rm -i -v pvg-models:/models -v pvg-data:/data pvg-gateway:dev sh -c \
      'uv pip install -q -p /app/.venv/bin/python kokoro-onnx==0.6.1 && python - /data/voices' \
      < spikes/voices/make_samples.py   (add --user root so uv can write to the app's environment)
"""

import asyncio
import json
import sys
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

FIRST = "Hi Toby, it's Pip."
TEXT = f"{FIRST} You've got the dentist at nine tomorrow, then lunch with Sam at one. Shall I set a reminder?"
PIPER_DIR = Path("/models/piper")
KOKORO_DIR = Path("/models/kokoro")
KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
MAX_SPEAKERS = 3  # for multi-speaker Piper voices


def write_wav(path: Path, pcm: np.ndarray, rate: int) -> float:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.astype(np.int16).tobytes())
    return len(pcm) / rate


def piper_samples(out: Path) -> list[dict]:
    from piper import PiperVoice, SynthesisConfig
    from piper.download_voices import VOICES_JSON, download_voice

    catalogue = json.load(urllib.request.urlopen(VOICES_JSON, timeout=60))
    names = sorted(k for k in catalogue if k.startswith(("en_GB-", "en_US-")))
    print(f"Piper catalogue: {len(names)} English voices", flush=True)
    rows = []
    for name in names:
        try:
            if not (PIPER_DIR / f"{name}.onnx").exists():
                download_voice(name, PIPER_DIR)
            voice = PiperVoice.load(str(PIPER_DIR / f"{name}.onnx"))
        except Exception as exc:
            print(f"  {name}: skipped ({type(exc).__name__}: {exc})", flush=True)
            continue
        speakers = max(1, voice.config.num_speakers)
        for speaker in range(min(speakers, MAX_SPEAKERS)):
            cfg = SynthesisConfig(speaker_id=speaker if speakers > 1 else None)
            t = time.monotonic()
            first = np.concatenate([c.audio_int16_array for c in voice.synthesize(FIRST, syn_config=cfg)])
            first_s = time.monotonic() - t
            t = time.monotonic()
            pcm = np.concatenate([c.audio_int16_array for c in voice.synthesize(TEXT, syn_config=cfg)])
            total_s = time.monotonic() - t
            label = name if speakers == 1 else f"{name} (speaker {speaker})"
            fname = f"piper-{name}" + (f"-s{speaker}" if speakers > 1 else "") + ".wav"
            audio_s = write_wav(out / fname, pcm, voice.config.sample_rate)
            rows.append({"file": fname, "engine": "piper", "voice": name, "speaker": speaker if speakers > 1 else None,
                         "label": label, "quality": name.rsplit("-", 1)[-1], "first_sentence_s": round(first_s, 3),
                         "rtf": round(total_s / audio_s, 3), "licence": "see the voice's MODEL_CARD"})
            print(f"  {label}: first sentence {first_s:.2f} s, RTF {total_s / audio_s:.2f}", flush=True)
    return rows


def kokoro_samples(out: Path) -> list[dict]:
    from kokoro_onnx import Kokoro

    KOKORO_DIR.mkdir(parents=True, exist_ok=True)
    for f in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin"):
        if not (KOKORO_DIR / f).exists():
            urllib.request.urlretrieve(f"{KOKORO_URL}/{f}", KOKORO_DIR / f)
    kokoro = Kokoro(str(KOKORO_DIR / "kokoro-v1.0.int8.onnx"), str(KOKORO_DIR / "voices-v1.0.bin"))
    voices = sorted(v for v in kokoro.get_voices() if v.startswith(("bf_", "bm_", "af_", "am_")))
    print(f"Kokoro: {len(voices)} English voices", flush=True)
    rows = []
    for v in voices:
        t = time.monotonic()
        lang = "en-gb" if v.startswith("b") else "en-us"
        kokoro.create(FIRST, voice=v, speed=1.0, lang=lang)
        first_s = time.monotonic() - t
        t = time.monotonic()
        samples, rate = kokoro.create(TEXT, voice=v, speed=1.0, lang=lang)
        total_s = time.monotonic() - t
        fname = f"kokoro-{v}.wav"
        audio_s = write_wav(out / fname, np.clip(samples, -1, 1) * 32767, rate)
        rows.append({"file": fname, "engine": "kokoro", "voice": v, "speaker": None, "label": f"Kokoro {v}",
                     "quality": "int8", "first_sentence_s": round(first_s, 3), "rtf": round(total_s / audio_s, 3),
                     "licence": "Apache 2.0"})
        print(f"  {v}: first sentence {first_s:.2f} s, RTF {total_s / audio_s:.2f}", flush=True)
    return rows


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for make in (piper_samples, kokoro_samples):
        try:
            rows += make(out)
        except Exception as exc:
            print(f"{make.__name__} failed: {type(exc).__name__}: {exc}", flush=True)
    (out / "index.json").write_text(json.dumps({"text": TEXT, "measured": time.strftime("%Y-%m-%d %H:%M UTC",
                                                                                        time.gmtime()),
                                                "voices": rows}, indent=1))
    print(f"{len(rows)} samples written", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
