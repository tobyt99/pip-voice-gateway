# ADR-003: Speech-to-text and text-to-speech models

Status: Proposed (11 Dec 2026)

## Context

Spec amendments 3 and 4 say to start speech-to-text on Whisper base and benchmark small, and to lean towards Kokoro for text-to-speech so Pip has one voice across Telegram replies and calls. Nod's own voice notes use Whisper base and Kokoro-82M via transformers.js (`src/providers/local-speech/models.ts` at Nod `eb59bce`). The CPU is a 6-core i5-8500B shared with Nod.

Measured on the host (`docs/discovery/host-baseline.md`, medians of 3 runs, `cpu_threads=4`):

| Model | Processing per short utterance | RTF |
|---|---|---|
| Whisper base int8, beam 1 | about 0.52-0.58 s | 0.05-0.11 |
| Whisper small int8, beam 1 | about 1.48-1.58 s | 0.14-0.31 |

| Engine | Time to first audio (3.0-3.5 s sentence) | Time to first audio (5.4 s sentence) | RTF |
|---|---|---|---|
| Piper en_GB-alba-medium | 0.14 s | 0.20 s | about 0.04 |
| Kokoro v1.0 `bf_emma` | 1.08-1.15 s | 1.83-1.87 s | 0.34-0.38 |

Licences (sources in `docs/discovery/pipecat-and-transport.md`):

- faster-whisper and CTranslate2 are MIT.
- Kokoro-82M weights are Apache-2.0 and kokoro-onnx is MIT, but its phonemiser chain uses GPL-3.0 components (phonemizer, espeak-ng).
- piper-tts 1.9.x is GPL-3.0. The alba voice dataset is CC BY 4.0.

All of these licences allow private use. They only matter if the gateway is distributed.

## Options

1. Whisper base + Kokoro `bf_emma`.
2. Whisper base + Piper alba.
3. Whisper small + either engine.
4. Make both text-to-speech engines configurable, choose by measured end-to-end latency and Toby's listening test.

## Decision

- **Speech-to-text: Whisper base, int8, beam 1, 4 threads**, preloaded at start-up. Small stays configurable for a word-error-rate comparison on a British English corpus in Phase 1. On this corpus small adds about 1 s per turn for no accuracy gain we could see (both read the LibriSpeech clips correctly, apart from one name error by base with beam 1).
- **Text-to-speech: Option 4, with Kokoro `bf_emma` as the default**, which keeps one voice with Nod's voice notes (amendment 3). Piper alba stays as the low-latency alternative behind the same interface. The gateway's segmenter should send a short first segment (clause-level) to Kokoro to limit its time to first audio.
- Revisit after Phase 1 measures full turns. Kokoro adds about 0.9 to 1.7 s before Pip starts speaking compared with Piper, a cost that Nod's own reply time (10.8 s for "pong", one sample) may dwarf, or may not.

## Consequences

- Pipecat's `KokoroTTSService` uses kokoro-onnx with `create_stream()`, the same runtime we measured, and `WhisperSTTService` uses faster-whisper. No custom service is needed. `WhisperSTTService` defaults to `distil-whisper-medium.en`, so the model must be set explicitly.
- Voice quality has not been judged. Toby's listening test of `bf_emma` and alba is an open question.
- The GPL-3.0 components only matter if the gateway is published. The public write-up should name the licences.
