"""Gateway settings, read from `PVG_*` environment variables.

Secrets (the Nod token) are read separately by the Nod adapter and never
appear in the configuration snapshot.
"""

import os
import platform
from dataclasses import asdict, dataclass, field
from importlib.metadata import PackageNotFoundError, version
from typing import Literal

import pip_gateway


def _env(name: str, default: str) -> str:
    return os.environ.get(f"PVG_{name}", default)


@dataclass(frozen=True)
class VadSettings:
    confidence: float = 0.7
    start_secs: float = 0.2
    stop_secs: float = 0.8
    min_volume: float = 0.6


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 7860
    db_path: str = "/data/telemetry.sqlite"
    models_dir: str = "/models"
    retention_days: int = 90
    adapter: Literal["mock", "nod"] = "mock"
    nod_url: str = "http://127.0.0.1:4310"
    nod_host_header: str = ""  # must match the host in Nod's NOD_PUBLIC_URL (Nod access.ts:39-61)
    nod_reply_timeout_s: float = 120.0
    # "cohere": Cohere Transcribe 2 Nano on the CPU (default); "whisper": faster-whisper.
    stt_engine: Literal["cohere", "whisper"] = "cohere"
    cohere_stt_model: str = "CohereLabs/cohere-transcribe-2.0-nano"
    stt_model: str = "base.en"  # English-only: same speed as base, better in noise (docs/phase-2/stt-accuracy.md)
    stt_compute_type: str = "int8"
    stt_threads: int = 4
    # Recorded, not settable: Pipecat 1.18 calls transcribe() without beam_size, so faster-whisper uses 5.
    stt_beam_size: int = 5
    stt_hotwords: str = ""  # names and words to bias Whisper towards, space separated
    tts_engine: Literal["piper", "kokoro"] = "piper"
    piper_voice: str = "en_GB-cori-medium"  # Toby chose it on the /voices page, 13 Dec 2026
    kokoro_voice: str = "bf_emma"
    vad: VadSettings = field(default_factory=VadSettings)
    # "smart": Silero pauses after 0.2 s and the smart-turn model decides; "vad": a fixed silence (vad.stop_secs).
    turn_detection: Literal["smart", "vad"] = "smart"
    smart_turn_vad_stop_secs: float = 0.2
    smart_turn_max_silence_secs: float = 1.5  # end the turn after this much silence whatever the model says
    got_it_cue: bool = True
    # ADR-005: a fast front model holds the conversation and hands off to the assistant adapter.
    front: bool = True  # used only when OPENROUTER_API_KEY is set
    front_model: str = "anthropic/claude-haiku-5.5"
    pip_config_dir: str = "/pip-config"
    recent_chat_count: int = 6
    words_file: str = ""  # Toby's word list; empty means the one shipped with the gateway
    call_summary: bool = True
    git_commit: str = "unknown"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            host=_env("HOST", cls.host),
            port=int(_env("PORT", str(cls.port))),
            db_path=_env("DB_PATH", cls.db_path),
            models_dir=_env("MODELS_DIR", cls.models_dir),
            retention_days=int(_env("RETENTION_DAYS", str(cls.retention_days))),
            adapter=_env("ADAPTER", cls.adapter),  # type: ignore[arg-type]
            nod_url=_env("NOD_URL", cls.nod_url),
            nod_host_header=_env("NOD_HOST", cls.nod_host_header),
            nod_reply_timeout_s=float(_env("NOD_REPLY_TIMEOUT_S", str(cls.nod_reply_timeout_s))),
            stt_engine=_env("STT_ENGINE", cls.stt_engine),  # type: ignore[arg-type]
            cohere_stt_model=_env("COHERE_STT_MODEL", cls.cohere_stt_model),
            stt_model=_env("STT_MODEL", cls.stt_model),
            stt_compute_type=_env("STT_COMPUTE_TYPE", cls.stt_compute_type),
            stt_threads=int(_env("STT_THREADS", str(cls.stt_threads))),
            stt_hotwords=_env("STT_HOTWORDS", cls.stt_hotwords),
            tts_engine=_env("TTS_ENGINE", cls.tts_engine),  # type: ignore[arg-type]
            piper_voice=_env("PIPER_VOICE", cls.piper_voice),
            kokoro_voice=_env("KOKORO_VOICE", cls.kokoro_voice),
            vad=VadSettings(
                confidence=float(_env("VAD_CONFIDENCE", str(VadSettings.confidence))),
                start_secs=float(_env("VAD_START_SECS", str(VadSettings.start_secs))),
                stop_secs=float(_env("VAD_STOP_SECS", str(VadSettings.stop_secs))),
                min_volume=float(_env("VAD_MIN_VOLUME", str(VadSettings.min_volume))),
            ),
            turn_detection=_env("TURN_DETECTION", cls.turn_detection),  # type: ignore[arg-type]
            smart_turn_vad_stop_secs=float(_env("SMART_TURN_VAD_STOP_SECS", str(cls.smart_turn_vad_stop_secs))),
            smart_turn_max_silence_secs=float(_env("SMART_TURN_MAX_SILENCE_SECS",
                                                   str(cls.smart_turn_max_silence_secs))),
            got_it_cue=_env("GOT_IT_CUE", "1" if cls.got_it_cue else "0") not in ("0", "false", "no"),
            front=_env("FRONT", "1" if cls.front else "0") not in ("0", "false", "no"),
            front_model=_env("FRONT_MODEL", cls.front_model),
            pip_config_dir=_env("PIP_CONFIG_DIR", cls.pip_config_dir),
            recent_chat_count=int(_env("RECENT_CHAT_COUNT", str(cls.recent_chat_count))),
            words_file=_env("WORDS_FILE", cls.words_file),
            call_summary=_env("CALL_SUMMARY", "1" if cls.call_summary else "0") not in ("0", "false", "no"),
            git_commit=_env("GIT_COMMIT", "unknown"),
        )

    @property
    def front_active(self) -> bool:
        return self.front and bool(os.environ.get("OPENROUTER_API_KEY"))

    @property
    def vad_stop_secs(self) -> float:
        """The silence after which Silero reports a pause."""
        return self.smart_turn_vad_stop_secs if self.turn_detection == "smart" else self.vad.stop_secs

    def snapshot(self, *, transport: str, adapter_name: str, adapter_version: str, nod_streaming: bool) -> dict:
        """Configuration snapshot (spec 8.5). Hashed into `configuration_id`."""
        return {
            "gateway_version": pip_gateway.__version__,
            "git_commit": self.git_commit,
            "pipecat_version": _package_version("pipecat-ai"),
            "transport": transport,
            "vad_provider": "silero",
            "vad_parameters": {**asdict(self.vad), "stop_secs": self.vad_stop_secs},
            "turn_detection": self.turn_detection,
            "smart_turn_max_silence_secs": self.smart_turn_max_silence_secs if self.turn_detection == "smart" else None,
            "got_it_cue": self.got_it_cue,
            "front_model": self.front_model if self.front_active else None,
            "stt_provider": "cohere-transcribe" if self.stt_engine == "cohere" else "faster-whisper",
            "stt_model": self.cohere_stt_model if self.stt_engine == "cohere" else self.stt_model,
            "stt_quantisation": "float32" if self.stt_engine == "cohere" else self.stt_compute_type,
            "stt_thread_count": self.stt_threads,
            "stt_beam_size": self.stt_beam_size,
            "stt_hotwords": bool(self.stt_hotwords),
            "tts_provider": self.tts_engine,
            "tts_voice": self.piper_voice if self.tts_engine == "piper" else self.kokoro_voice,
            "nod_adapter": adapter_name,
            "nod_adapter_version": adapter_version,
            "nod_streaming_enabled": nod_streaming,
            "nod_reply_timeout_s": self.nod_reply_timeout_s,
            "host_architecture": platform.machine(),
        }


def _package_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "unknown"
