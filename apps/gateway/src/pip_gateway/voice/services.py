"""Build the speech services from settings (ADR-003).

Models load once per process and are reused by every session, so a session
is ready as soon as it connects (spec 15: models preloaded).
"""

from pathlib import Path

from faster_whisper import WhisperModel
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.services.piper.tts import PiperTTSService
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.transcriptions.language import Language

from pip_gateway.config import Settings
from pip_gateway.voice.cohere_stt import CohereSTTService, load_cohere
from pip_gateway.voice.turn_gate import SmartTurnGate

_whisper_models: dict[tuple, WhisperModel] = {}


def load_whisper(settings: Settings) -> WhisperModel:
    key = (settings.stt_model, settings.stt_compute_type, settings.stt_threads)
    if key not in _whisper_models:
        _whisper_models[key] = WhisperModel(
            settings.stt_model,
            device="cpu",
            compute_type=settings.stt_compute_type,
            cpu_threads=settings.stt_threads,
            download_root=str(Path(settings.models_dir) / "whisper"),
        )
    return _whisper_models[key]


class ThreadedWhisperSTTService(WhisperSTTService):
    """WhisperSTTService with a fixed thread count and a shared, preloaded model.

    Pipecat 1.18 builds its own `WhisperModel` without `cpu_threads`
    (services/whisper/stt.py:362). Phase 0 measured 4 threads on the host.
    """

    def __init__(self, *, settings_: Settings, **kwargs) -> None:
        self._gateway_settings = settings_
        super().__init__(
            device="cpu",
            compute_type=settings_.stt_compute_type,
            settings=WhisperSTTService.Settings(model=settings_.stt_model, language=Language.EN,
                                                hotwords=settings_.stt_hotwords or None),
            **kwargs,
        )

    def _load(self) -> None:
        self._model = load_whisper(self._gateway_settings)


def make_vad(settings: Settings) -> VADProcessor:
    params = VADParams(
        confidence=settings.vad.confidence,
        start_secs=settings.vad.start_secs,
        stop_secs=settings.vad_stop_secs,
        min_volume=settings.vad.min_volume,
    )
    return VADProcessor(vad_analyzer=SileroVADAnalyzer(sample_rate=16000, params=params))


def make_turn_gate(settings: Settings) -> SmartTurnGate | None:
    if settings.turn_detection != "smart":
        return None
    analyzer = LocalSmartTurnAnalyzerV3(
        cpu_count=1,
        sample_rate=16000,
        params=SmartTurnParams(stop_secs=settings.smart_turn_max_silence_secs),
    )
    return SmartTurnGate(analyzer)


def load_stt(settings: Settings) -> None:
    """Load the speech-to-text model before the gateway reports ready (spec 15)."""
    if settings.stt_engine == "cohere":
        load_cohere(settings.cohere_stt_model, settings.stt_threads)
    else:
        load_whisper(settings)


def make_stt(settings: Settings) -> SegmentedSTTService:
    if settings.stt_engine == "cohere":
        return CohereSTTService(model_id=settings.cohere_stt_model, threads=settings.stt_threads)
    return ThreadedWhisperSTTService(settings_=settings)


def make_tts(settings: Settings) -> TTSService:
    if settings.tts_engine == "kokoro":
        # Imported here: kokoro-onnx is an optional install.
        from pipecat.services.kokoro.tts import KokoroTTSService

        kokoro_dir = Path(settings.models_dir) / "kokoro"
        return KokoroTTSService(
            model_path=str(kokoro_dir / "kokoro-v1.0.onnx"),
            voices_path=str(kokoro_dir / "voices-v1.0.bin"),
            settings=KokoroTTSService.Settings(voice=settings.kokoro_voice, language=Language.EN_GB),
        )
    return PiperTTSService(
        download_dir=Path(settings.models_dir) / "piper",
        settings=PiperTTSService.Settings(voice=settings.piper_voice),
    )
