# Phase 0 summary

11 Dec 2026. Details: `docs/nod-integration.md`, `host-baseline.md`, `pipecat-and-transport.md` and ADR-001 to ADR-004 (all Proposed).

## Findings

- **Nod version drift.** The host runs Nod `eb59bce` (4 Dec). The local clone is `4178ac0`, which is 162 commits behind, with large changes to thread and turn handling. All Nod findings come from the deployed commit.
- **Nod interface confirmed.**
  - Requests use `POST /api/messages`, which returns 200 in 45 ms before any reply. Replies arrive through SSE `GET /api/events` and `GET /api/state`. Stopping uses `POST /api/thread/stop`.
  - Authentication is a bearer token plus a `Host` header matching `NOD_PUBLIC_URL`.
  - `clientMessageId` is idempotent: a repeat with the same payload returns the same ids, and a repeat with a different payload gets 409.
- **Live pong turn.**
  - Sent at 18:05 UTC into the main thread, with Toby's approval.
  - Turn status: queued at 45 ms, running by about 1.0 s, "pong" saved at 10.8 s.
  - **No text was streamed.** Pip's first model step was a tool call, and Nod only streams the first model message of a turn.
- **Host.**
  - i5-8500B with 6 cores and 6 threads, AVX2, 30 GiB RAM.
  - Nearly idle: Nod's whole stack uses about 1.3 GiB and 1-2% CPU at rest.
- **Speech-to-text** (faster-whisper int8, 4 threads).
  - About 0.55 s per short utterance for base and about 1.5 s for small, roughly flat for clips of 5 to 11 s.
  - Every case ran faster than real time (real-time factor at most 0.35).
- **Text-to-speech.**
  - Piper alba: time to first audio 0.14 to 0.20 s, real-time factor about 0.04.
  - Kokoro `bf_emma`: time to first audio 1.1 to 1.9 s, real-time factor about 0.35.
  - Both run faster than real time.
- **Pipecat.**
  - 1.18.0 (BSD-2) supports SmallWebRTC (production-ready), Silero, faster-whisper, Kokoro (kokoro-onnx) and Piper on x86-64 CPU.
  - Whisper transcribes after each segment ends, with no partial transcripts.
- **Remote access.**
  - Tailscale is on neither machine.
  - The Cloudflare tunnel carries WebSockets but not UDP, so WebRTC media needs Tailscale or TURN.

## Where this contradicts the spec

1. **Thread choice (amendment 7) has only one option.** Nod has one shared thread for web, Telegram and WhatsApp, and starting a new one is disabled in production. Voice joins the main conversation.
2. **Streaming (amendment 2) is partial.** Most Pip replies that use a tool first will arrive whole, with no deltas. Design for both paths.
3. **Cancellation (FR-06).** Nod's Stop cancels all work in the thread, including tasks. The gateway must not call it on barge-in. Barge-in stops playback only.
4. **The 2 s target (section 15) looks out of reach while Nod is in the loop.** Before speech processing even starts, Nod waits 900 ms (`NOD_BURST_COALESCE_MS`), then runs memory preparation, an intent call and tool steps. Pong took 10.8 s (one sample). Speech processing adds about 0.7 s with base and Piper, or about 1.7 to 2.4 s with base and Kokoro.
5. **Approvals by voice (amendment 5) need a gateway guard.** The gateway never sends `approvalAnswer`, but Nod's model reads a free-text "yes" as an answer when an approval is pending. The gateway must check `/api/state` and hold back utterances while an approval or question is open.
6. **Licences.** piper-tts 1.9 is now GPL-3.0, and Kokoro's phonemiser pulls in GPL-3.0 espeak-ng. Both are fine for private use and matter only if the gateway is distributed.

## Decisions (Toby, 12 Dec 2026)

1. **Thread.** Voice shares the main conversation. (ADR-001)
2. **Speakable replies.** The gateway adds a per-turn instruction in `text` and shows the clean transcript, with a voice marker, in `displayText`. No Nod preference rule. (ADR-001)
3. **Coalescing delay.** `NOD_BURST_COALESCE_MS` stays as it is, to be revisited after Phase 1 measures real turns. (ADR-001)
4. **Remote access.** Cloudflare Realtime TURN for media, with the page and signalling over the existing tunnel, behind Cloudflare Access (to confirm). Toby adds the tunnel hostname himself. (ADR-002)
5. **Pending questions.** Only approvals block voice. Pip's questions can be answered by voice, as plain text. (ADR-001)
6. **Voice.** Piper alba is the default, with Kokoro `bf_emma` configurable. Chosen without a listening test. (ADR-003)
7. **Retention.** Timings and events only, with no words or audio, kept for 90 days and linked to Nod message ids. (ADR-004)

## Recommendation

**Go for Phase 1, with a change of plan:**

- Build the vertical slice on the LAN with a mock adapter first, then the real Nod adapter as ADR-001 describes (both reply paths, the approval guard, no Nod cancellation).
- Make Nod-side latency the main thing Phase 1 measures: time to first delta, time to saved message, coalescing wait and tool steps, over at least 20 real turns.
- Decide whether the latency is acceptable from those numbers, not from the 2 s target. Spec 15 already asks for the measured constraint to be reported rather than hidden.
- Add remote access through Cloudflare TURN once the LAN slice works. This needs Toby to add the tunnel hostname and create a TURN key.
