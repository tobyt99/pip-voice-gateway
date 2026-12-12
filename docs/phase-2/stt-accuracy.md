# Speech-to-text accuracy and speed (Phase 2b)

Measured 12 Dec 2026, 18:13 UTC, on the target host (load average 0.47 at start), in a throwaway container from the gateway image. Script: `spikes/stt-accuracy/run.py`. faster-whisper, int8, 4 threads, English.

23 clips with known text, 69 s in total: the 20 latency-run questions (Piper `en_GB-alan-medium`, synthetic) plus the JFK and two LibriSpeech fixtures. Each in three conditions: clean; light noise (about 25 dB below speech); and "narrowband", an 8 kHz round trip plus a little noise, as a rough stand-in for a Bluetooth headset microphone. Word error rate after lower-casing and stripping punctuation.

| Model | Beam | Clean WER | Noise WER | Narrowband WER | Median time per clip |
|---|---|---|---|---|---|
| base (in use) | 5 | 1.1% | 4.4% | 3.3% | 0.54 s |
| base | 1 | 2.2% | 5.6% | 5.0% | 0.54 s |
| base.en | 5 | 1.1% | 1.1% | 3.3% | 0.51 s |
| small.en | 5 | 1.1% | 1.1% | 1.1% | 1.50 s |
| small.en | 1 | 1.1% | 1.1% | 1.1% | 1.48 s |
| distil-small.en | 5 | 6.7% | 1.7% | 2.2% | 1.37 s |
| distil-medium.en | 5 | 1.1% | 1.7% | 2.2% | 3.8 to 4.5 s |
| large-v3-turbo | 5 | 1.1% | 1.1% | 1.1% | 6.9 to 9.2 s |

Notes:

- The gateway's `PVG_STT_BEAM_SIZE=1` was never passed to Whisper: Pipecat 1.18 calls `transcribe` without `beam_size`, so the live gateway has run faster-whisper's default beam of 5. Beam 1 is no faster on these short clips.
- The remaining 1.1% on the best models is the same couple of words in every condition, partly my text normalisation.
- These are clear, synthetic or read speakers. Toby's own voice on AirPods is the real test; this only ranks the models.
