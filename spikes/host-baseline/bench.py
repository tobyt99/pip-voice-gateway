"""Phase 0 throwaway benchmark: faster-whisper STT and Kokoro/Piper TTS on CPU.

Each case: 1 warm-up, then 3 timed runs. Timing uses time.perf_counter.
STT RTF = processing seconds / audio seconds.
TTS RTF = synthesis seconds / generated audio seconds.
TTS time to first audio = seconds until the first audio chunk is yielded by the
engine's streaming API (Kokoro create_stream, Piper synthesize iterator).
Prints one JSON line per timed run, then a summary JSON object.
"""

import asyncio
import io
import json
import os
import platform
import statistics
import sys
import time
from importlib.metadata import version

import numpy as np
import pyarrow.parquet as pq
import soundfile as sf

CACHE = "/cache"
RUNS = 3
STT_THREADS = int(os.environ.get("STT_THREADS", "4"))
SENTENCES = [
    "Your next meeting is at half past three with the design team.",
    "I've added milk, eggs and a loaf of bread to the shopping list, and I'll remind you when you're near the shop.",
]
results = []


def emit(rec):
    results.append(rec)
    print(json.dumps(rec), flush=True)


def load_clips():
    import soxr

    clips = []
    # jfk.flac is 44.1 kHz; resample to 16 kHz with soxr (outside the timed region).
    # faster-whisper's decode_audio fails with the current PyAV release.
    a, sr = sf.read(f"{CACHE}/audio/jfk.flac", dtype="float32")
    if a.ndim == 2:  # the file is stereo; mix down to mono
        a = a.mean(axis=1)
    clips.append(("jfk", soxr.resample(a, sr, 16000).astype("float32"), 16000))
    table = pq.read_table(f"{CACHE}/audio/librispeech_dummy.parquet").to_pylist()
    picked = 0
    for row in table:
        a, s = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32")
        dur = len(a) / s
        if 3.0 <= dur <= 8.0:
            clips.append((f"ls-{row['id']}", a, s))
            picked += 1
        if picked == 2:
            break
    return clips


def bench_stt(clips):
    from faster_whisper import WhisperModel

    for model_name in ("base", "small"):
        t0 = time.perf_counter()
        model = WhisperModel(model_name, device="cpu", compute_type="int8",
                             cpu_threads=STT_THREADS, download_root=f"{CACHE}/whisper")
        load_s = time.perf_counter() - t0
        emit({"kind": "stt_load", "model": model_name, "load_s": round(load_s, 3)})
        for beam in (1, 5):
            for clip_id, audio, sr in clips:
                assert sr == 16000, sr
                dur = len(audio) / sr
                for run in range(RUNS + 1):
                    t0 = time.perf_counter()
                    segs, _ = model.transcribe(audio, language="en", beam_size=beam,
                                               vad_filter=False)
                    text = " ".join(s.text.strip() for s in segs)  # generator: forces decoding
                    el = time.perf_counter() - t0
                    if run == 0:
                        continue
                    emit({"kind": "stt", "model": model_name, "beam": beam, "clip": clip_id,
                          "audio_s": round(dur, 3), "proc_s": round(el, 4),
                          "rtf": round(el / dur, 4), "run": run, "text": text})


def bench_piper():
    from piper import PiperVoice

    t0 = time.perf_counter()
    voice = PiperVoice.load(f"{CACHE}/piper/en_GB-alba-medium.onnx")
    emit({"kind": "tts_load", "engine": "piper", "load_s": round(time.perf_counter() - t0, 3)})
    for i, text in enumerate(SENTENCES):
        for run in range(RUNS + 1):
            t0 = time.perf_counter()
            first = None
            samples = 0
            sr = None
            for chunk in voice.synthesize(text):
                if first is None:
                    first = time.perf_counter() - t0
                samples += len(chunk.audio_int16_array)
                sr = chunk.sample_rate
            el = time.perf_counter() - t0
            if run == 0:
                continue
            dur = samples / sr
            emit({"kind": "tts", "engine": "piper", "voice": "en_GB-alba-medium", "sentence": i,
                  "ttfa_s": round(first, 4), "synth_s": round(el, 4), "audio_s": round(dur, 3),
                  "rtf": round(el / dur, 4), "run": run})


def bench_kokoro():
    from kokoro_onnx import Kokoro

    for variant in ("kokoro-v1.0.int8.onnx", "kokoro-v1.0.onnx"):
        t0 = time.perf_counter()
        kokoro = Kokoro(f"{CACHE}/kokoro/{variant}", f"{CACHE}/kokoro/voices-v1.0.bin")
        emit({"kind": "tts_load", "engine": "kokoro", "model": variant,
              "load_s": round(time.perf_counter() - t0, 3)})

        async def one(text):
            t0 = time.perf_counter()
            first = None
            samples = 0
            sr = None
            async for audio, rate in kokoro.create_stream(text, voice="bf_emma", speed=1.0,
                                                          lang="en-gb"):
                if first is None:
                    first = time.perf_counter() - t0
                samples += len(audio)
                sr = rate
            return first, time.perf_counter() - t0, samples / sr

        for i, text in enumerate(SENTENCES):
            for run in range(RUNS + 1):
                first, el, dur = asyncio.run(one(text))
                if run == 0:
                    continue
                emit({"kind": "tts", "engine": "kokoro", "model": variant, "voice": "bf_emma",
                      "sentence": i, "ttfa_s": round(first, 4), "synth_s": round(el, 4),
                      "audio_s": round(dur, 3), "rtf": round(el / dur, 4), "run": run})


def summarise():
    groups = {}
    for r in results:
        if r["kind"] == "stt":
            key = ("stt", r["model"], f"beam{r['beam']}", r["clip"])
        elif r["kind"] == "tts":
            key = ("tts", r["engine"], r.get("model", r["voice"]), f"s{r['sentence']}")
        else:
            continue
        groups.setdefault(key, []).append(r)
    out = []
    for key, rs in groups.items():
        row = {"case": "/".join(key), "n": len(rs),
               "median_rtf": round(statistics.median(r["rtf"] for r in rs), 3),
               "max_rtf": round(max(r["rtf"] for r in rs), 3),
               "audio_s": rs[0]["audio_s"]}
        if key[0] == "stt":
            row["median_proc_s"] = round(statistics.median(r["proc_s"] for r in rs), 3)
        else:
            row["median_ttfa_s"] = round(statistics.median(r["ttfa_s"] for r in rs), 3)
            row["median_synth_s"] = round(statistics.median(r["synth_s"] for r in rs), 3)
        out.append(row)
    return out


if __name__ == "__main__":
    env = {"python": sys.version.split()[0], "machine": platform.machine(),
           "cpu_count": os.cpu_count(), "stt_threads": STT_THREADS,
           "packages": {p: version(p) for p in ("faster-whisper", "ctranslate2", "onnxruntime",
                                                 "kokoro-onnx", "piper-tts")}}
    print(json.dumps({"kind": "env", **env}), flush=True)
    which = sys.argv[1:] or ["stt", "piper", "kokoro"]
    if "stt" in which:
        bench_stt(load_clips())
    if "piper" in which:
        bench_piper()
    if "kokoro" in which:
        bench_kokoro()
    print(json.dumps({"kind": "summary", "rows": summarise()}), flush=True)
