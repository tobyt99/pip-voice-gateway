"""HTTP server: serves the call page and handles WebRTC signalling.

It binds to loopback only and is reached through an SSH port-forward, so the
browser sees `http://localhost`, which counts as a secure context for the
microphone. There is no authentication yet; it must not be exposed beyond
loopback until there is (spec 13, ADR-002).

The call page lives in `web/` and is served at `/`. Signalling routes mirror
Pipecat's development runner (pipecat/runner/run.py 1217-1350), so Pipecat's
prebuilt test client still works at `/client/`.

Usage: python -m pip_gateway.server
"""

import asyncio
import json
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from loguru import logger as loguru_logger
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner
from pipecat_ai_prebuilt.frontend import PipecatPrebuiltUI

import pip_gateway
from pip_gateway.adapters.base import AssistantAdapter
from pip_gateway.adapters.front import FrontAdapter
from pip_gateway.adapters.front_model import OpenRouterFrontModel
from pip_gateway.adapters.front_prompt import load_guide
from pip_gateway.adapters.mock import MockAdapter
from pip_gateway.adapters.nod import NodAdapter
from pip_gateway.config import Settings
from pip_gateway.voice.words import WordList
from pip_gateway.ids import new_id
from pip_gateway.telemetry import events as ev
from pip_gateway.telemetry import retention, schema
from pip_gateway.telemetry.store import Telemetry
from pip_gateway.voice.services import load_stt, make_stt, make_tts, make_turn_gate, make_vad
from pip_gateway.voice.turn_processor import TtsAudioObserver, VoiceTurnProcessor

log = logging.getLogger(__name__)

TRANSPORT = "smallwebrtc-lan"
WEB = Path(__file__).parent / "web"
NO_CACHE = {"Cache-Control": "no-cache"}


def make_adapter(settings: Settings) -> AssistantAdapter:
    if settings.adapter == "mock":
        return MockAdapter(first_token_delay_s=0.3, chunk_delay_s=0.05)
    if settings.adapter == "nod":
        # The token comes only from the environment and is never logged (hard rule 5).
        token = os.environ.get("NOD_AUTH_TOKEN")
        if not token or not settings.nod_host_header:
            raise RuntimeError("NOD_AUTH_TOKEN and PVG_NOD_HOST must be set for the Nod adapter")
        return NodAdapter(base_url=settings.nod_url, token=token, host_header=settings.nod_host_header,
                          reply_timeout_s=settings.nod_reply_timeout_s)
    raise ValueError(f"unknown adapter {settings.adapter!r}")


class Gateway:
    """Owns the shared pieces and the one active call (Phase 1: one user, one call)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.telemetry = Telemetry(settings.db_path)
        self.adapter = make_adapter(settings)
        self.webrtc = SmallWebRTCRequestHandler()
        self.pending: set[str] = set()
        self.active_session: str | None = None
        self.turns: VoiceTurnProcessor | None = None
        self.ready = False

    async def start(self) -> None:
        await self.telemetry.start()
        await asyncio.to_thread(self._prune)
        await self.adapter.connect()
        # Spec 15: models load before the gateway reports ready.
        await asyncio.to_thread(load_stt, self.settings)
        await asyncio.to_thread(make_tts, self.settings)
        self.ready = True

    def _prune(self) -> None:
        conn = schema.connect(self.settings.db_path)
        try:
            schema.migrate(conn)
            deleted = retention.prune(conn, self.settings.retention_days)
            log.info("retention: deleted %s", deleted)
        finally:
            conn.close()

    async def stop(self) -> None:
        await self.webrtc.close()
        await self.adapter.close()
        await self.telemetry.stop()

    async def _post_call_summary(self, front: FrontAdapter, session_id: str) -> None:
        """Post a short summary of the call's front-model-only parts to the Nod chat (ADR-005)."""
        post_note = getattr(self.adapter, "post_note", None)
        if post_note is None:
            return
        try:
            summary = await asyncio.wait_for(front.call_summary(), timeout=30)
            if summary:
                await post_note(f"[Voice call summary, for your memory. No reply needed.]\n{summary}",
                                f"🎙️ Call summary: {summary}")
                self.telemetry.emit(ev.CALL_SUMMARY_POSTED, session_id=session_id, char_count=len(summary))
        except Exception as exc:  # a lost summary must not break anything
            self.telemetry.emit(ev.ERROR_OCCURRED, session_id=session_id, component="front",
                                error_type="call_summary", detail=str(exc)[:300], retryable=False)

    async def run_call(self, connection: SmallWebRTCConnection, session_id: str) -> None:
        settings = self.settings
        self.active_session = session_id
        config_id = self.telemetry.register_configuration(
            settings.snapshot(transport=TRANSPORT, adapter_name=self.adapter.name,
                              adapter_version=self.adapter.version,
                              nod_streaming=self.adapter.capabilities.streaming)
        )
        transport = SmallWebRTCTransport(
            webrtc_connection=connection,
            params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
        )
        tts = make_tts(settings)
        words = WordList.load(settings.words_file or None)  # read per call, so edits apply on the next call
        front: FrontAdapter | None = None
        if settings.front_active:
            # The key comes only from the environment and is never logged (hard rule 5).
            front = FrontAdapter(
                front=OpenRouterFrontModel(api_key=os.environ["OPENROUTER_API_KEY"], model=settings.front_model),
                nod=self.adapter, telemetry=self.telemetry, session_id=session_id, configuration_id=config_id,
                guide=load_guide(settings.pip_config_dir), recent_chat_count=settings.recent_chat_count,
                words=words.briefing(),
            )
        turns = VoiceTurnProcessor(adapter=front or self.adapter, telemetry=self.telemetry, session_id=session_id,
                                   configuration_id=config_id, got_it_cue=settings.got_it_cue, words=words)
        self.turns = turns
        gate = make_turn_gate(settings)
        pipeline = Pipeline([transport.input(), make_vad(settings), *([gate] if gate else []), make_stt(settings),
                             turns, tts, transport.output()])
        worker = PipelineWorker(
            pipeline,
            params=PipelineParams(enable_metrics=True),
            observers=[TtsAudioObserver(tts, turns)],
            idle_timeout_secs=None,
        )
        outcome = "ended"

        @transport.event_handler("on_app_message")
        async def _app_message(_transport, message, _sender):
            if isinstance(message, dict) and message.get("type") == "stop_speaking":
                await turns.stop_speaking()

        @transport.event_handler("on_client_disconnected")
        async def _disconnected(_transport, _client):
            await worker.cancel(reason="client disconnected")

        self.telemetry.emit(ev.SESSION_STARTED, session_id=session_id, configuration_id=config_id,
                            transport=TRANSPORT)
        try:
            await WorkerRunner(handle_sigint=False).run(worker)
        except Exception as exc:
            outcome = "failed"
            self.telemetry.emit(ev.ERROR_OCCURRED, session_id=session_id, component="pipeline",
                                error_type=type(exc).__name__, detail=str(exc)[:500], retryable=True)
            raise
        finally:
            if front is not None:
                await front.close()
                if settings.call_summary:
                    asyncio.create_task(self._post_call_summary(front, session_id))
            self.telemetry.emit(ev.SESSION_ENDED, session_id=session_id, outcome=outcome)
            if self.active_session == session_id:
                self.active_session = None
                self.turns = None


def create_app(settings: Settings) -> FastAPI:
    gateway = Gateway(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await gateway.start()
        yield
        await gateway.stop()

    app = FastAPI(title="Pip Voice Gateway", version=pip_gateway.__version__, lifespan=lifespan)
    app.state.gateway = gateway
    app.mount("/client", PipecatPrebuiltUI)
    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/", include_in_schema=False)
    async def page():
        return FileResponse(WEB / "index.html", headers=NO_CACHE)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest():
        return FileResponse(WEB / "manifest.webmanifest", media_type="application/manifest+json", headers=NO_CACHE)

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker():
        return FileResponse(WEB / "sw.js", media_type="text/javascript", headers=NO_CACHE)

    voices_dir = Path(settings.db_path).parent / "voices"

    def voice_index() -> dict:
        try:
            index = json.loads((voices_dir / "index.json").read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "No voice samples yet")
        current = settings.piper_voice if settings.tts_engine == "piper" else settings.kokoro_voice
        for v in index.get("voices", []):
            v["current"] = v.get("voice") == current and not v.get("speaker")
        return index

    @app.get("/voices", include_in_schema=False)
    async def voices_page():
        return FileResponse(WEB / "voices.html", headers=NO_CACHE)

    @app.get("/api/v1/voices")
    async def voices():
        return voice_index()

    @app.get("/voices/audio/{name}", include_in_schema=False)
    async def voice_audio(name: str):
        if name not in {v["file"] for v in voice_index().get("voices", [])}:
            raise HTTPException(404, "Unknown sample")
        return FileResponse(voices_dir / name, media_type="audio/wav")

    @app.get("/api/v1/client-config")
    async def client_config():
        return {
            "assistant": "pip" if gateway.adapter.name == "nod" else "test",
            "iceServers": [],
        }

    @app.get("/api/v1/health")
    async def health():
        return {
            "ready": gateway.ready,
            "telemetry_degraded": gateway.telemetry.degraded,
            "adapter": gateway.adapter.name,
            "call_active": gateway.active_session is not None,
            "turn_active": gateway.turns is not None and gateway.turns.current_turn is not None,
        }

    @app.post("/start")
    async def start(request: Request):
        if not gateway.ready:
            raise HTTPException(503, "Models are still loading. Try again in a few seconds.")
        if gateway.active_session is not None:
            raise HTTPException(409, "A call is already active. End it first.")
        session_id = new_id()
        gateway.pending.add(session_id)
        return {"sessionId": session_id}

    @app.api_route("/sessions/{session_id}/api/offer", methods=["POST", "PATCH"])
    async def offer(session_id: str, request: Request, background_tasks: BackgroundTasks):
        if session_id not in gateway.pending and session_id != gateway.active_session:
            raise HTTPException(404, "Unknown session")
        body = await request.json()
        if request.method == "PATCH":
            await gateway.webrtc.handle_patch_request(SmallWebRTCPatchRequest(
                pc_id=body["pc_id"], candidates=[IceCandidate(**c) for c in body.get("candidates", [])]))
            return {"status": "success"}

        webrtc_request = SmallWebRTCRequest(sdp=body["sdp"], type=body["type"], pc_id=body.get("pc_id"),
                                            restart_pc=body.get("restart_pc"))

        async def on_connection(connection: SmallWebRTCConnection) -> None:
            gateway.pending.discard(session_id)
            background_tasks.add_task(gateway.run_call, connection, session_id)

        return await gateway.webrtc.handle_web_request(request=webrtc_request,
                                                       webrtc_connection_callback=on_connection)

    return app


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO)
    # Pipecat logs through loguru at DEBUG by default, including every transcript.
    # The gateway stores no words (ADR-004), so keep its logs at INFO.
    loguru_logger.remove()
    loguru_logger.add(sys.stderr, level="INFO")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
