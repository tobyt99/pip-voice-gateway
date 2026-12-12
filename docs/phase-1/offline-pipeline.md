# Offline pipeline run (Phase 1, step 1)

Measured 12 Dec 2026, 12:07 to 12:09 UTC, on the target host. Load average 1.00 at start, 1.02 at end. Gateway commit `eef7f20`, image `pvg-gateway:eef7f20`.

## What ran

The full gateway pipeline, without a browser: Silero VAD (confidence 0.7, start 0.2 s, stop 0.8 s) → faster-whisper base int8, 4 threads, beam 1 → turn processor → **mock assistant** (instant, non-streaming reply) → Piper `en_GB-alba-medium` → a stand-in output sink. The three fixture clips (`tests/fixtures/audio`) were fed in 20 ms chunks at real-time pace, each followed by 2 s of silence. Four runs; the first is a warm-up.

The JFK clip has a pause longer than 0.8 s, so VAD splits it into two turns. That gives 4 turns per run, 16 in total. The rest of the clip arrived while a turn was in progress and was ignored and recorded, as designed until barge-in exists (8 `turn.ignored` events).

## Results (runs 1 to 3, 12 turns)

| Metric | Range | Method |
|---|---|---|
| Speech-to-text, VAD stop to transcript | 0.53 to 0.64 s | server monotonic clock |
| Whisper compute only | 0.50 to 0.64 s (20 segments, all 4 runs) | Pipecat processing metric |
| Piper time to first audio | 0.06 to 0.18 s | first `TTSSpeakFrame` to first audio frame |
| Speech end to first synthesised audio (mock assistant) | 1.43 to 1.59 s | estimated speech end (VAD stop minus 0.8 s) to first audio frame |

The warm-up run's numbers fall in the same ranges.

## What this says

- With an instant assistant, the gateway itself takes about 1.4 to 1.6 s from the end of speech to the first audio. About 0.8 s of that is the VAD silence window, the time VAD waits to be sure you have stopped, which is a setting. Whisper base is about 0.55 s and Piper about 0.1 s.
- Not included: network, browser playback, and Nod. Nod's 0.9 s wait plus its own processing comes on top (one "pong" took 10.8 s in Phase 0).
- The 0.8 s silence window is the largest gateway-side cost and the easiest to tune. Shorter windows cut people off mid-pause (the JFK split shows a natural pause longer than 0.8 s). It is a Phase 2 tuning item.

## Commands

From the laptop, in `apps/gateway`:

```sh
C=$(git rev-parse --short HEAD)
tar c --exclude .venv --exclude .pytest_cache --exclude __pycache__ . \
  | ssh nod "docker build -q --build-arg GIT_COMMIT=$C -t pvg-gateway:$C -t pvg-gateway:dev -"
ssh nod 'docker volume create pvg-models; docker volume create pvg-data;
  docker run --rm -v pvg-models:/models pvg-gateway:dev'   # downloads and loads the models
```

From the repo root, to copy the fixtures in:

```sh
tar c -C tests/fixtures audio | ssh nod 'docker run --rm -i -v pvg-data:/data pvg-gateway:dev sh -c "mkdir -p /data/fixtures && tar x -C /data/fixtures"'
```

Each run:

```sh
ssh nod 'docker run --rm -v pvg-models:/models -v pvg-data:/data -e PVG_DB_PATH=/data/offline.sqlite pvg-gateway:dev \
  python -m pip_gateway.voice.offline /data/offline-out/runN \
  /data/fixtures/audio/jfk.wav /data/fixtures/audio/ls-1272-128104-0000.wav /data/fixtures/audio/ls-1272-128104-0001.wav'
ssh nod 'docker run --rm -v pvg-data:/data pvg-gateway:dev python -m pip_gateway.report /data/offline.sqlite'
```

The database volume must be mounted read-write even for reading, because SQLite in WAL mode needs its shared-memory file.

## Scripted WebRTC call over the home network (step 2)

Measured 12 Dec 2026, 12:11 to 12:12 UTC. Gateway commit `2d34eb4`, running as `pvg-gateway` with host networking, bound to loopback. The laptop reached it through `ssh -L 7860:127.0.0.1:7860 nod`; media went directly over the home network (no STUN or TURN).

`apps/gateway/scripts/call_probe.py` placed a WebRTC call from the laptop with aiortc, played two LibriSpeech fixtures as the microphone, and timed the reply audio it received. The mock assistant here streams, with a 0.3 s delay before the first word.

| Clip | Server: speech end to first synthesised audio | Laptop: clip end to first reply audio received |
|---|---|---|
| ls-1272-128104-0000 | 1.96 s | 2.07 s |
| ls-1272-128104-0001 | 1.89 s | 1.99 s |

Two samples only. The connection held, both turns completed and the session closed cleanly when the call ended. Browser playback is not included.
