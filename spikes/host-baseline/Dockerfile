# Throwaway Phase 0 benchmark image. Not gateway code.
FROM python:3.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates libsndfile1 espeak-ng \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
      faster-whisper==1.2.1 \
      kokoro-onnx==0.6.1 \
      piper-tts==1.9.1 \
      soundfile pyarrow numpy soxr

WORKDIR /bench
COPY fetch.sh bench.py ./
CMD ["sh", "-c", "./fetch.sh && python -I bench.py"]
