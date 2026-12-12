"""Synthesise the latency-run prompts as 16 kHz mono WAV clips.

Runs inside the gateway image, with a Piper voice different from the reply
voice so the two are easy to tell apart in recordings:

    docker run --rm -i -v pvg-models:/models -v pvg-data:/data pvg-gateway:dev \\
      python - PROMPTS.txt OUT_DIR < scripts/make_clips.py

with the prompts file already copied into the data volume.
"""

import sys
import wave
from pathlib import Path

import numpy as np
import soxr
from piper import PiperVoice
from piper.download_voices import download_voice

VOICE = "en_GB-alan-medium"
MODELS = Path("/models/piper")


def main(prompts: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    if not (MODELS / f"{VOICE}.onnx").exists():
        download_voice(VOICE, MODELS)
    voice = PiperVoice.load(str(MODELS / f"{VOICE}.onnx"))
    for n, text in enumerate(prompts.read_text().splitlines(), start=1):
        pcm = np.concatenate([c.audio_int16_array for c in voice.synthesize(text)])
        pcm16k = soxr.resample(pcm, voice.config.sample_rate, 16_000).astype(np.int16)
        with wave.open(str(out_dir / f"q{n:02d}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16_000)
            w.writeframes(pcm16k.tobytes())
        print(f"q{n:02d}.wav {len(pcm16k) / 16_000:.1f} s")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
