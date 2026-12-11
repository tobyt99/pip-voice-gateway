# Host baseline (Phase 0)

Measured 11 Dec 2026 on the target host, the 2018 Mac mini running Ubuntu. Every figure below was measured on that host. Exploratory: three timed runs per case, one machine state, no confidence intervals.

## Hardware and OS

Measured with `lscpu`, `nproc`, `free -h`, `uptime`, `df -h /`, `/etc/os-release` and `grep avx /proc/cpuinfo` over `ssh nod` at 17:35 UTC.

| Item | Value |
|---|---|
| CPU | Intel Core i5-8500B @ 3.00 GHz (max 4.1 GHz) |
| Cores / threads | 6 cores, 1 thread per core, 6 logical CPUs |
| SIMD | AVX2 present on all 6 CPUs; no AVX-512 |
| RAM | 30 GiB usable (32 GB installed); 27 GiB available at idle; 8 GiB swap, unused |
| Disk | 402 GB root, 13% used |
| OS / kernel | Ubuntu 26.04.1 LTS, kernel 7.3.7-1-t2-resolute |
| Docker | Engine 29.10.1, Compose v5.8.1 |
| Uptime and load | 6 days; load average 0.40 / 0.39 / 0.31 |

## Idle resource use

Three `docker stats --no-stream` samples, 5 s apart, from 17:35:43 UTC. No privileged access. `top -bn1` showed CPU 97.1% idle.

| Container | CPU % (3 samples) | Memory | Limit |
|---|---|---|---|
| nod-toby-server-1 (Nod) | 1.2 / 1.0 / 1.4 | 570 MiB | 2 GiB |
| nod-browser-nod-toby | 2.0 / 13.8 / 2.2 | 628 MiB | 3 GiB |
| nod-toby-postgres-1 | 0.9 / 8.6 / 1.3 | 67-69 MiB | none |
| nod-workspace, workspace-network, runtime | ≤4.2 | 1-23 MiB | various |
| n8n-n8n-1 | 0.1-0.3 | 578 MiB | 2 GiB |
| n8n-postgres-1 | ≤0.04 | 89 MiB | 1 GiB |
| waha | ≤0.07 | 313 MiB | 1 GiB |
| cloudflared | ≤0.5 | 19 MiB | none |

Nod's whole stack uses about 1.3 GiB at idle and only brief CPU spikes. Docker CPU % is per CPU, so 100% means one full core out of 6. During the speech-to-text benchmark a single sample showed the benchmark container at 380.8% and the Nod server at 0.3%.

## Speech-to-text: faster-whisper, int8, CPU

### Setup

- Image `pvg-spike-bench:phase0` (`spikes/host-baseline/Dockerfile`), from `python:3.12-slim-bookworm` (Python 3.12.16).
- Packages: faster-whisper 1.2.1, ctranslate2 4.9.2, onnxruntime 1.32.0.
- `WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=4)`, `language="en"`, `vad_filter=False`, beam sizes 1 and 5. The container had no CPU limit.

### Clips

| Clip | Length | Source and licence |
|---|---|---|
| `jfk` | 11.0 s | JFK inaugural address excerpt from the faster-whisper test data, US public domain. Stereo 44.1 kHz, mixed to mono and resampled to 16 kHz with soxr outside the timed region. |
| `ls-1272-128104-0000` | 5.9 s | LibriSpeech validation-clean (CC BY 4.0), from `hf-internal-testing/librispeech_asr_dummy` |
| `ls-1272-128104-0001` | 4.8 s | same source |

### Method

For each model, beam size and clip: one untimed warm-up, then 3 timed runs. Each run is timed with `time.perf_counter` around `transcribe()` plus full consumption of the segment generator. Real-time factor = processing time ÷ audio length.

### Results

Run 2026-12-11 18:11:50 to 18:12:47 UTC. Load average at start 2.67, a leftover from the previous run. Medians of 3 runs:

| Model | Beam | jfk 11.0 s | ls-0000 5.9 s | ls-0001 4.8 s |
|---|---|---|---|---|
| base | 1 | 0.58 s (RTF 0.053) | 0.55 s (0.094) | 0.52 s (0.108) |
| base | 5 | 0.63 s (0.057) | 0.64 s (0.109) | 0.56 s (0.116) |
| small | 1 | 1.58 s (0.143) | 1.48 s (0.253) | 1.51 s (0.314) |
| small | 5 | 1.69 s (0.154) | 1.77 s (0.303) | 1.66 s (0.344) |

The largest single-run value in any case was RTF 0.352 (small, beam 5, ls-0001).

### Transcripts

Both models transcribed all three clips correctly. The only difference was base with beam 1 writing "Mr. Kultur's" for "Mr. Quilter's" on ls-0001.

### Reading the numbers

- **Processing time is roughly constant for short clips:** about 0.55 s for base and about 1.5 s for small, whatever the clip length. Whisper pads its input to a 30 s window (inference from the flat timings), so for short voice turns the fixed cost per utterance matters more than the real-time factor.
- **Model loading:** base loaded in 0.75 s from cache. Small took 84 s on first use, which includes the download, so it is not a cold-start figure.

## Text-to-speech

### Setup

- Same image. Packages: piper-tts 1.9.1 and kokoro-onnx 0.6.1, both on onnxruntime 1.32.0.
- Piper voice: `en_GB-alba-medium` (dataset CC BY 4.0).
- Kokoro: Kokoro-82M v1.0 ONNX, run with the int8 model and with the fp32 model, voice `bf_emma`, `lang="en-gb"`, speed 1.0.

### Sentences

- s0: "Your next meeting is at half past three with the design team."
- s1: "I've added milk, eggs and a loaf of bread to the shopping list, and I'll remind you when you're near the shop."

### Method

- One warm-up, then 3 timed runs.
- Time to first audio is the time until the first chunk arrives from the engine's streaming API (Piper's `synthesize()` iterator, Kokoro's `create_stream()`).
- Real-time factor = total synthesis time ÷ length of the generated audio.
- Both engines split work at sentence boundaries, so for these one-sentence inputs time to first audio equals total synthesis time.

### Results

Run 2026-12-11 18:08:29 to 18:11:20 UTC, with load average 0.99 at start. Medians of 3 runs:

| Engine | Model | s0 time to first audio | s0 RTF | s1 time to first audio | s1 RTF | Load time |
|---|---|---|---|---|---|---|
| Piper | en_GB-alba-medium | 0.14 s (3.5 s audio) | 0.041 | 0.20 s (5.4 s audio) | 0.036 | 0.27 s |
| Kokoro | v1.0 int8 | 1.15 s (3.0 s audio) | 0.378 | 1.83 s (5.4 s audio) | 0.340 | 0.34 s |
| Kokoro | v1.0 fp32 | 1.08 s (3.0 s audio) | 0.365 | 1.87 s (5.4 s audio) | 0.345 | 0.55 s |

The largest single-run value was RTF 0.393 (Kokoro fp32, s0).

### Reading the numbers

- Both engines run faster than real time.
- Kokoro's time to first audio is about 8 to 9 times Piper's, and grows with sentence length. A gateway that sends Kokoro long first sentences adds over a second before Pip starts speaking. Splitting the first sentence at a clause boundary would help (untested).
- The int8 Kokoro model is not faster than fp32 on this CPU.
- **Not measured:** voice quality (needs a listening test by Toby), CPU % per engine, and either engine running at the same time as speech-to-text or a Nod turn (spec 24.4 question 5).

## Not measured in Phase 0

- Load running at the same time as Nod, speech-to-text and text-to-speech.
- Thread-count sweeps (only `cpu_threads=4` was run).
- The tiny model.
- Silero VAD cost.
- Nod's own transformers.js Whisper and Kokoro, which Nod reaches through the app, not a route.

## Commands

Run from the laptop in `spikes/host-baseline/`. Image build, with the context piped over SSH so nothing is left on the host filesystem:

```sh
tar c Dockerfile fetch.sh bench.py | ssh nod 'docker build -q -t pvg-spike-bench:phase0 -'
```

Model and audio download into a named volume:

```sh
ssh nod 'docker volume create pvg-spike-cache; docker run --rm -v pvg-spike-cache:/cache pvg-spike-bench:phase0 ./fetch.sh'
```

Full benchmark run:

```sh
ssh nod 'date -u +%FT%TZ; cat /proc/loadavg; docker run --rm --name pvg-spike-bench -v pvg-spike-cache:/cache pvg-spike-bench:phase0 python -I bench.py; date -u +%FT%TZ; cat /proc/loadavg'
```

Speech-to-text only:

```sh
ssh nod 'docker run --rm --name pvg-spike-bench -v pvg-spike-cache:/cache pvg-spike-bench:phase0 python -I bench.py stt'
```

Idle baseline:

```sh
ssh nod 'for i in 1 2 3; do docker stats --no-stream --format "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}"; sleep 5; done'
```

Raw per-run JSON is in `spikes/host-baseline/results/`. In `2026-12-11T1808Z-all.jsonl` the `jfk` speech-to-text rows are **invalid**: the stereo array was fed in unmixed and gave empty transcripts. Use `2026-12-11T1811Z-stt-rerun.jsonl` for speech-to-text, and the 1808Z file for text-to-speech.

## Leftovers on the host

- Image `pvg-spike-bench:phase0` (1.16 GB).
- Volume `pvg-spike-cache` (1.15 GB of models and audio).

Both are kept for Phase 1 reruns. Remove them with `docker rmi pvg-spike-bench:phase0 && docker volume rm pvg-spike-cache`.
