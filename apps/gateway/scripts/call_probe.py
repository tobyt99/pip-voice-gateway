"""Place a WebRTC call to the gateway from a script, as a browser would.

Plays each WAV clip as the microphone, one at a time. After each clip it
waits until the gateway reports the turn closed (health `turn_active`), then
a short pause, then plays the next. Silence is sent in between. Records what
comes back and reports, per clip, the time from the end of the clip to the
first reply audio received. Run from the laptop with the SSH port-forward
open:

    uv run python scripts/call_probe.py http://localhost:7860 OUT_DIR clip.wav [...]

"Client-observed" here means received by this script over the network. It
does not include browser playback. The first audio heard may be the
gateway's holding line rather than Pip's reply; the server telemetry keeps
the two apart.
"""

import asyncio
import fractions
import json
import os
import sys
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np
from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription
from av import AudioFrame

RATE = 16_000
FRAME_MS = 20
SAMPLES = RATE * FRAME_MS // 1000
REPLY_RMS = 300  # int16 RMS above which received audio counts as speech
PAUSE_S = float(os.environ.get("PROBE_PAUSE_S", "2"))  # quiet after a turn closes, before the next clip
TURN_WAIT_S = float(os.environ.get("PROBE_TURN_WAIT_S", "150"))  # give up waiting for a turn to close
FOLLOW_UP_WAIT_S = float(os.environ.get("PROBE_FOLLOW_UP_WAIT_S", "0"))  # then wait this long for a follow-up turn
# Barge-in: play this clip BARGE_AFTER_S after each reply starts, and time how long the reply takes to stop.
BARGE_CLIP = os.environ.get("PROBE_BARGE_CLIP")
BARGE_AFTER_S = float(os.environ.get("PROBE_BARGE_AFTER_S", "1.0"))
TONE_WINDOW_S = 0.6
SILENCE = np.zeros(SAMPLES, dtype=np.int16)


class ClipTrack(MediaStreamTrack):
    """Sends silence, or a clip when `play()` is called, at real-time pace."""

    kind = "audio"

    def __init__(self) -> None:
        super().__init__()
        self.sent = 0
        self.start: float | None = None
        self._clip: np.ndarray | None = None
        self._pos = 0
        self._done: asyncio.Event | None = None
        self.clip_end: float | None = None

    def play(self, clip: np.ndarray) -> asyncio.Event:
        self._clip, self._pos, self._done = clip, 0, asyncio.Event()
        return self._done

    async def recv(self) -> AudioFrame:
        if self.start is None:
            self.start = time.monotonic()
        due = self.start + self.sent / RATE
        if (delay := due - time.monotonic()) > 0:
            await asyncio.sleep(delay)
        chunk = SILENCE
        if self._clip is not None:
            chunk = self._clip[self._pos:self._pos + SAMPLES]
            self._pos += SAMPLES
            if len(chunk) < SAMPLES:
                chunk = np.concatenate([chunk, SILENCE[:SAMPLES - len(chunk)]])
            if self._pos >= len(self._clip):
                self._clip = None
                self.clip_end = time.monotonic()
                self._done.set()
        frame = AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = RATE
        frame.pts = self.sent
        frame.time_base = fractions.Fraction(1, RATE)
        self.sent += SAMPLES
        return frame


def speech_onset_s(pcm: np.ndarray, threshold: int = 500) -> float:
    """Seconds of leading near-silence in a clip."""
    loud = np.flatnonzero(np.abs(pcm) > threshold)
    return loud[0] / RATE if len(loud) else 0.0


def load(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, path
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def post(url: str, body: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def turn_active(base: str) -> bool:
    with urllib.request.urlopen(f"{base}/api/v1/health", timeout=5) as resp:
        return bool(json.loads(resp.read()).get("turn_active"))


async def wait_for_turn(base: str) -> str:
    """Wait for the gateway to open and then close the turn for the clip just played."""
    started = time.monotonic()
    seen = False
    while time.monotonic() - started < TURN_WAIT_S:
        active = await asyncio.to_thread(turn_active, base)
        seen = seen or active
        if seen and not active:
            return "closed"
        if not seen and time.monotonic() - started > 5:
            return "no turn"  # VAD or STT never opened one
        await asyncio.sleep(0.25)
    return "still open"


async def wait_for_follow_up(base: str) -> bool:
    """After a turn closes, wait for a follow-up turn to open and close again."""
    started = time.monotonic()
    while time.monotonic() - started < FOLLOW_UP_WAIT_S:
        if await asyncio.to_thread(turn_active, base):
            await wait_for_turn(base)
            return True
        await asyncio.sleep(0.5)
    return False


async def barge_in(base, track, clip_end, speech_starts, levels) -> tuple[str, str]:
    """Wait for the reply to start, talk over it, and time how long it takes to stop."""
    deadline = time.monotonic() + TURN_WAIT_S
    # Skip the got-it tone, which arrives about 0.3 s after the clip ends.
    while not any(s > clip_end + TONE_WINDOW_S for s in speech_starts):
        if time.monotonic() > deadline:
            return "no reply to interrupt", "n/a"
        await asyncio.sleep(0.05)
    await asyncio.sleep(BARGE_AFTER_S)
    barge = load(Path(BARGE_CLIP))
    played = time.monotonic()
    await track.play(barge).wait()
    onset = played + speech_onset_s(barge)
    await wait_for_turn(base)  # the barge-in turn itself
    # The reply has stopped at the first run of 10 quiet frames (200 ms) after the onset.
    after = [(t, rms) for t, rms in levels if t >= onset]
    for i in range(len(after) - 9):
        if all(rms <= REPLY_RMS for _, rms in after[i:i + 10]):
            return "interrupted", f"{after[i][0] - onset:.2f} s"
    return "reply never went quiet", "n/a"


async def main(base: str, out_dir: Path, clip_paths: list[Path]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    track = ClipTrack()
    pc = RTCPeerConnection()
    pc.addTrack(track)
    received = bytearray()
    received_rate = 48_000
    speech_starts: list[float] = []
    levels: list[tuple[float, float]] = []  # (arrival time, RMS) of every received frame
    in_speech = False
    quiet_frames = 0
    done = asyncio.Event()

    @pc.on("track")
    def on_track(remote):
        async def consume():
            nonlocal received_rate, in_speech, quiet_frames
            while not done.is_set():
                try:
                    frame = await remote.recv()
                except Exception:
                    return
                pcm = frame.to_ndarray().astype(np.int16).reshape(-1)
                if frame.layout.name == "stereo":
                    pcm = pcm[::2]
                received_rate = frame.sample_rate
                received.extend(pcm.tobytes())
                rms = float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2))) if len(pcm) else 0.0
                levels.append((time.monotonic(), rms))
                if rms > REPLY_RMS:
                    quiet_frames = 0
                    if not in_speech:
                        in_speech = True
                        speech_starts.append(time.monotonic())
                else:
                    quiet_frames += 1
                    if in_speech and quiet_frames > 50:  # 1 s of quiet ends a reply
                        in_speech = False
        asyncio.ensure_future(consume())

    session = post(f"{base}/start", {"transport": "webrtc"})
    offer = await pc.createOffer()
    await pc.setLocalDescription(offer)
    answer = post(f"{base}/sessions/{session['sessionId']}/api/offer",
                  {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type})
    await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
    print(f"session {session['sessionId']}", flush=True)
    await asyncio.sleep(2)

    for path in clip_paths:
        if pc.connectionState in ("failed", "closed"):
            print("connection lost", flush=True)
            break
        await track.play(load(path)).wait()
        end = track.clip_end
        if BARGE_CLIP:
            status, barge = await barge_in(base, track, end, speech_starts, levels)
            print(f"{path.name}: {status}; speech onset to reply audio stopping: {barge}", flush=True)
            await asyncio.sleep(PAUSE_S)
            continue
        status = await wait_for_turn(base)
        if FOLLOW_UP_WAIT_S and status == "closed":
            follow_up = await wait_for_follow_up(base)
            status += "; follow-up turn" if follow_up else "; no follow-up"
        reply = next((s for s in speech_starts if s > end), None)
        latency = f"{reply - end:.2f} s" if reply else "no reply heard"
        heard = ", ".join(f"{s - end:.1f}" for s in speech_starts if s > end)
        print(f"{path.name}: turn {status}; clip end to first audio received: {latency}; "
              f"audio started at +[{heard}] s", flush=True)
        await asyncio.sleep(PAUSE_S)

    done.set()
    state = pc.connectionState
    await pc.close()

    with wave.open(str(out_dir / "received.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(received_rate)
        w.writeframes(bytes(received))
    print(f"connection: {state}; received {len(received) / 2 / received_rate:.1f} s of audio")


if __name__ == "__main__":
    base, out, *clips = sys.argv[1:]
    asyncio.run(main(base.rstrip("/"), Path(out), [Path(c) for c in clips]))
