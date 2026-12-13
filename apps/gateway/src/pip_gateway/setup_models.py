"""Download and load every configured model once (spec 18: documented setup step).

Usage: python -m pip_gateway.setup_models
"""

import time

from pip_gateway.config import Settings
from pip_gateway.voice.services import load_stt, make_tts


def main() -> None:
    settings = Settings.from_env()
    start = time.monotonic()
    load_stt(settings)
    stt = settings.cohere_stt_model if settings.stt_engine == "cohere" else f"whisper {settings.stt_model}"
    print(f"{stt} ready in {time.monotonic() - start:.1f} s")
    start = time.monotonic()
    make_tts(settings)
    voice = settings.piper_voice if settings.tts_engine == "piper" else settings.kokoro_voice
    print(f"{settings.tts_engine} {voice} ready in {time.monotonic() - start:.1f} s")


if __name__ == "__main__":
    main()
