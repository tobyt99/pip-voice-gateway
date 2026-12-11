#!/bin/sh
# Downloads models and audio into /cache (a throwaway named volume). Idempotent.
set -eu
C=/cache
mkdir -p $C/audio $C/kokoro $C/piper

get() { [ -s "$2" ] || curl -fsSL --retry 3 -o "$2" "$1"; }

# Audio: JFK inaugural excerpt (US public domain), from the faster-whisper test data.
get https://raw.githubusercontent.com/SYSTRAN/faster-whisper/master/tests/data/jfk.flac $C/audio/jfk.flac
# LibriSpeech (CC BY 4.0) validation-clean sample, via the HF dummy subset.
get https://huggingface.co/datasets/hf-internal-testing/librispeech_asr_dummy/resolve/main/clean/validation-00000-of-00001.parquet $C/audio/librispeech_dummy.parquet

# Kokoro-82M ONNX (fp32 and int8) and voices.
K=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
get $K/kokoro-v1.0.onnx $C/kokoro/kokoro-v1.0.onnx
get $K/kokoro-v1.0.int8.onnx $C/kokoro/kokoro-v1.0.int8.onnx
get $K/voices-v1.0.bin $C/kokoro/voices-v1.0.bin

# Piper British English voice.
P=https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alba/medium
get $P/en_GB-alba-medium.onnx $C/piper/en_GB-alba-medium.onnx
get $P/en_GB-alba-medium.onnx.json $C/piper/en_GB-alba-medium.onnx.json

echo "fetch ok" >&2
