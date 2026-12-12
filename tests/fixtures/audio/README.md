# Audio fixtures

16 kHz mono 16-bit WAV, exported from the Phase 0 benchmark clips (`spikes/host-baseline/fetch.sh`). Stereo was mixed to mono and resampled with soxr.

| File | Length | Source | Licence |
|---|---|---|---|
| `jfk.wav` | 11.0 s | JFK inaugural address excerpt, faster-whisper test data | US public domain |
| `ls-1272-128104-0000.wav` | 5.9 s | LibriSpeech validation-clean, via `hf-internal-testing/librispeech_asr_dummy` | CC BY 4.0, LibriSpeech (Panayotov et al., 2015) |
| `ls-1272-128104-0001.wav` | 4.8 s | same | CC BY 4.0 |

None of these are short assistant commands in British English. A recorded British English command set is still needed for Phase 3 benchmarking.
