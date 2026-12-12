"""Place a WebRTC call to the gateway from a script, as a browser would.

Plays each WAV clip as the microphone (followed by silence), records what
comes back, and reports the time from the end of each clip to the first
reply audio received. Run from the laptop with the SSH port-forward open:

    uv run python scripts/call_probe.py http://localhost:7860 OUT_DIR clip.wav [...]

"Client-observed" here means received by this script over the network. It
does not include browser playback.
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
GAP_S = float(os.environ.get("PROBE_GAP_S", "8"))  # silence after each clip, so the reply can finish


class ClipTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self, clips: list[np.ndarray]) -> None:
        super().__init__()
        gap = np.zeros(int(RATE * GAP_S), dtype=np.int16)
        parts, self.clip_end_samples, offset = [], [], 0
        for clip in clips:
            parts += [clip, gap]
            offset += len(clip)
            self.clip_end_samples.append(offset)
            offset += len(gap)
        self.pcm = np.concatenate(parts)
        self.sent = 0
        self.start: float | None = None
        self.clip_end_times: list[float] = []

    async def recv(self) -> AudioFrame:
        if self.start is None:
            self.start = time.monotonic()
        due = self.start + self.sent / RATE
        if (delay := due - time.monotonic()) > 0:
            await asyncio.sleep(delay)
        chunk = self.pcm[self.sent:self.sent + SAMPLES]
        if len(chunk) < SAMPLES:
            chunk = np.zeros(SAMPLES, dtype=np.int16)
        frame = AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = RATE
        frame.pts = self.sent
        frame.time_base = fractions.Fraction(1, RATE)
        self.sent += SAMPLES
        while len(self.clip_end_times) < len(self.clip_end_samples) and \
                self.sent >= self.clip_end_samples[len(self.clip_end_times)]:
            self.clip_end_times.append(time.monotonic())
        return frame

    @property
    def finished(self) -> bool:
        return self.sent >= len(self.pcm)


def load(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, path
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def post(url: str, body: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


async def main(base: str, out_dir: Path, clip_paths: list[Path]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    track = ClipTrack([load(p) for p in clip_paths])
    pc = RTCPeerConnection()
    pc.addTrack(track)
    received = bytearray()
    received_rate = 48_000
    speech_starts: list[float] = []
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

    while not track.finished:
        await asyncio.sleep(0.2)
        if pc.connectionState in ("failed", "closed"):
            break
    done.set()
    state = pc.connectionState
    await pc.close()

    with wave.open(str(out_dir / "received.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(received_rate)
        w.writeframes(bytes(received))

    print(f"connection: {state}; session {session['sessionId']}; "
          f"received {len(received) / 2 / received_rate:.1f} s of audio")
    for path, end in zip(clip_paths, track.clip_end_times):
        reply = next((s for s in speech_starts if s > end), None)
        latency = f"{reply - end:.2f} s" if reply else "no reply heard"
        print(f"{path.name}: clip end to first reply audio received: {latency}")


if __name__ == "__main__":
    base, out, *clips = sys.argv[1:]
    asyncio.run(main(base.rstrip("/"), Path(out), [Path(c) for c in clips]))
