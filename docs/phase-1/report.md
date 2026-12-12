# Phase 1 report: instrumented vertical slice

12 Dec 2026. Gateway commit `88fd74f`. Evidence: `offline-pipeline.md`, `latency-run.md`, telemetry in the `pvg-data` volume on the host.

## Recommendation: go, with the two-second goal dropped

The slice works end to end against the real Nod: browser or scripted WebRTC call, VAD, Whisper, Nod on the main thread, Piper, playback, and one telemetry row per turn. The two-second goal (spec section 15) is not reachable, and the gateway is not what stops it. Of the 8.8 s median, Nod accounts for about 7 s. Spec 15 asks for the constraint to be reported, not hidden, so: **Nod sets the floor at about 7 s for simple questions**.

A voice mode at about 9 s for simple questions, with a holding line on slower ones and background answers spoken when they arrive, is usable for hands-free questions. It is not a conversation. Whether that is worth Phase 2 is Toby's call.

## Numbers (15 simple questions, real Nod, measured on the host)

| | Median | Range |
|---|---|---|
| Speech end to first synthesised audio | 8.77 s | 8.04 to 9.96 s |
| of which Nod, request to first streamed text | 6.99 s | 6.18 to 8.14 s |
| of which Nod, request to turn running | 1.10 s | 1.09 to 1.16 s |
| of which gateway: silence window + Whisper + POST + Piper | about 1.5 s | |
| Laptop, clip end to reply audio received | 8.97 s | 8.29 to 9.63 s |

Whisper base real-time factor 0.12 to 0.18. Gateway CPU median 41% of one core, peak 235%. Memory 711 MiB. No errors, dropped or ignored turns in the run. Fifteen samples are too few for a meaningful p95; the maximum is given instead.

## What Phase 1 found

1. **Nod is the latency.** About 1.1 s passes before Nod starts the turn (its burst-coalescing wait, Phase 0) and about 6 s more before the first word.
2. **Tool questions take longer, and sometimes much longer.** 13 to 39 s in Pip's own turn, and one turn took 4 min 24 s with no explanation in Nod's log.
3. **Pip sometimes answers later, from a background task.** It says "I'll check" and posts the answer 55 to 90 s later. The gateway now speaks these on the call (verified live once).
4. **The gateway's own share is small.** 0.8 s of it is the VAD silence window, a setting.

## Built in Phase 1

Pipecat pipeline, mock and Nod adapters, approval guard, voice instruction with clean `displayText`, holding line after 8 s, deferral at 120 s, spoken background answers, SQLite telemetry with derived per-turn metrics, a scripted WebRTC call probe, and 60 unit tests.

## Not done or not measured

- Browser playback latency, interruption (barge-in) and the 250 ms interruption target: Phase 2.
- Remote access (Cloudflare TURN and Access): waiting on the tunnel hostname and TURN key from Toby.
- Voice choice: Toby wants to pick the voice. A short list to compare is a Phase 2 item.
- The live developer panel and CSV export (spec amendment 10): the report command exists, the panel does not.

## Options to make it faster (for Phase 2, none changes Nod without Toby)

- Shorten the VAD silence window from 0.8 s: saves up to about 0.3 s, at the risk of cutting in on pauses.
- Revisit Nod's burst-coalescing wait (decision 4): up to about 0.9 s, but it is Nod configuration, so Toby's decision.
- The model Nod uses for Pip sets the roughly 6 s to first word. That is Nod configuration, not the gateway.
