# Pipecat, speech services and transport (Phase 0)

Checked 11 Dec 2026. Sources:

- PyPI JSON metadata
- the pipecat-ai 1.18.0, aiortc 1.17.2 and aioice 0.15.1 wheels, read, not installed
- docs.pipecat.ai
- the GitHub licence API
- Hugging Face model cards
- Cloudflare, Tailscale and WebKit documentation

Claims marked *unverified* come from anecdotal sources or inference.

## Pipecat

- **Version:** `pipecat-ai` 1.18.0, released 5 Dec 2026, Python ≥3.11, BSD-2-Clause, "Production/Stable" (https://pypi.org/pypi/pipecat-ai/json; https://github.com/pipecat-ai/pipecat/releases/tag/v1.18.0).
- **Core dependencies** include onnxruntime, so Silero VAD and Smart Turn v3 need no extra.
- **Relevant extras:**
  - `webrtc` (aiortc)
  - `websocket` (fastapi)
  - `whisper` (faster-whisper ~=1.2.1)
  - `kokoro` (kokoro-onnx ≥0.5,<1)
  - `piper` (piper-tts ≥1.3,<2)
  - `runner`
  - Avoid `local-smart-turn`: it pulls in torch and transformers.

## Transports

- **SmallWebRTCTransport:**
  - Status: documented as production-ready (https://docs.pipecat.ai/server/services/transport/small-webrtc).
  - Built on aiortc (BSD-3-Clause). ICE servers are passed to both server and client.
  - STUN or TURN is needed off the LAN, and TURN is recommended for production. The docs say production must run over HTTPS.
  - aioice has no UDP port-range option (aioice 0.15.1 source), so the gateway container needs `network_mode: host`. This is an inference.
- **Client packages:** `@pipecat-ai/client-js` 1.19.0 and `@pipecat-ai/small-webrtc-transport` 1.12.0, both BSD-2-Clause (npm registry). The client defaults to no ICE servers.
- **WebSocket transports:** "best suited for prototyping and controlled network environments". WebRTC is recommended for client apps (https://docs.pipecat.ai/server/services/transport/websocket-server, .../fastapi-websocket). `WebsocketServerTransport` is deprecated in favour of `SingleClientWebsocketServerTransport`.

## Services

| Function | Pipecat class | Runtime | Streaming | CPU x86-64 |
|---|---|---|---|---|
| VAD | `SileroVADAnalyzer` | bundled Silero ONNX on onnxruntime (MIT) | n/a | yes |
| Turn end | `LocalSmartTurnAnalyzerV3` | bundled ONNX, BSD-2-Clause weights | n/a | yes |
| Speech-to-text | `WhisperSTTService` | faster-whisper / CTranslate2 (MIT); default model distil-whisper-medium.en, so set `base` explicitly | **No.** Segmented: transcribes after the VAD segment ends | yes; AVX2 present on host |
| Text-to-speech | `KokoroTTSService` | kokoro-onnx (MIT), weights Apache-2.0; phonemiser uses GPL-3.0 espeak-ng and phonemizer | per sentence via `create_stream()` | yes |
| Text-to-speech | `PiperTTSService` / `PiperHttpTTSService` | piper-tts 1.9.1 (GPL-3.0, OHF-Voice/piper1-gpl) | per sentence | yes |

Measured performance is in `host-baseline.md`.

## British English Piper voices

Licences are from the MODEL_CARD files on huggingface.co/rhasspy/piper-voices.

| Licence | Voices |
|---|---|
| CC BY 4.0 | alba-medium, cori-medium, vctk-medium, aru-medium |
| Public domain | cori-high |
| CC BY-SA 4.0 | northern_english_male-medium, southern_english_female-low |
| Attribution required ("Jenny (Dioco)") | jenny_dioco-medium |
| Avoid | semaine-medium (CC BY-NC-SA 4.0), alan-* ("not licensed for commercial use") |

## Kokoro British voices

bf_alice, bf_emma, bf_isabella, bf_lily, bm_daniel, bm_fable, bm_george, bm_lewis (https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md). bf_emma is the best-trained of them and is also in Nod's local voice list.

## Remote access

Observed on 11 Dec 2026:

- **Host:** no `tailscale` binary, `tailscaled` inactive, no `/var/lib/tailscale`, no tailscale interface, no tailscale or coturn packages.
- **Laptop:** no `tailscale` on PATH, no `/Applications/Tailscale.app`, no 100.x address.

| Path | UDP media? | Notes |
|---|---|---|
| Existing Cloudflare tunnel | **No.** Public hostnames carry HTTP(S), WebSocket and TCP over WebSocket, but no UDP (https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/routing-to-tunnel/protocols/) | Fine for the page, signalling and WebSocket audio |
| Tailscale | Yes, WireGuard point-to-point, with DERP relay fallback (https://tailscale.com/kb/1232/derp-servers) | `tailscale serve` gives HTTPS on `*.ts.net` (https://tailscale.com/kb/1312/serve). iPhone needs the app on, and only one VPN at a time. *Unverified:* iOS Safari WebRTC over a tailnet (anecdotal reports only) |
| Cloudflare Realtime TURN | Yes, relayed, over UDP 3478/443, TCP or TLS (https://developers.cloudflare.com/realtime/turn/) | First 1,000 GB a month free, then $0.05/GB (https://developers.cloudflare.com/realtime/sfu/pricing/); short-lived credentials minted by the gateway |
| WebSocket audio | n/a (TCP) | No new infrastructure; prototyping-grade per Pipecat; custom browser audio path |

## iPhone Safari microphone

- **HTTPS:** getUserMedia needs a secure context (https://webkit.org/blog/7763/a-closer-look-into-webrtc/).
- **User gesture:** start audio from a tap (https://webkit.org/blog/7734/auto-play-policy-changes-for-macos/).
- **Home-screen apps:** getUserMedia has worked in home-screen web apps since iOS 13.4 (https://bugs.webkit.org/show_bug.cgi?id=185448). Repeated permission prompts have been reported (https://bugs.webkit.org/show_bug.cgi?id=215884).
- **Screen lock and backgrounding:** expect capture to stop when the screen locks or the app is backgrounded (https://bugs.webkit.org/show_bug.cgi?id=226620; *unverified on current iOS, needs a device test*). Spec 7.3 already puts this out of scope. The client should detect track `mute` and recover.
