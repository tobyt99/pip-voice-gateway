# Latency run against the real Nod (Phase 1, step 4)

Measured 12 Dec 2026, 14:22 to 14:28 UTC, on the target host. Gateway commit `bb50af2` (image `pvg-gateway:bb50af2`), Nod adapter, main thread. One WebRTC call, session `01M9NA3JJQVBBYX4X6MDDBR092`, 20 turns. Host load average 0.44 at start, 1.78 at its peak.

## Method

- The 20 questions Toby approved (`apps/gateway/tests/fixtures/latency/prompts.txt`) were synthesised with Piper `en_GB-alan-medium`, a different voice from the reply voice, by `apps/gateway/scripts/make_clips.py`. Whisper base transcribed all 20 understandably beforehand (three small slips such as "leap here").
- `apps/gateway/scripts/call_probe.py` placed the call from the laptop over the home network (signalling through an SSH port-forward, media direct), played each clip, waited for the gateway's health check to report the turn closed, paused 2 s, then played the next.
- Server timings come from the gateway's telemetry (`python -m pip_gateway.report`), on the server monotonic clock. Definitions are in `telemetry/metrics.py`. "Speech end" is VAD stop minus the 0.8 s silence window.
- CPU and memory: `docker stats --no-stream` on the gateway container about every 5 s, 79 samples. The host has 6 logical CPUs (`nproc`), so 100% is one core.
- Nod-side facts below come from read-only `GET /api/state` after the run.

## Results: 15 questions Pip answered without tools

| Stage | Range | Median |
|---|---|---|
| VAD silence window (setting) | 0.80 s | 0.80 s |
| Speech-to-text | 0.52 to 0.57 s | 0.54 s |
| POST to Nod returning | 73 to 100 ms | 78 ms |
| Nod: request to turn running | 1.09 to 1.16 s | 1.10 s |
| Nod: request to first streamed text | 6.18 to 8.14 s | 6.99 s |
| Piper first audio | 45 to 240 ms | 150 ms |
| **Speech end to first synthesised audio** | **8.04 to 9.96 s** | **8.77 s** |
| Laptop: clip end to first reply audio received | 8.29 to 9.63 s | 8.97 s |

All 15 streamed. Nod accounts for about 7 s of the 8.8 s. The gateway's own share is about 1.5 s, most of it the 0.8 s silence window.

## Results: 5 questions that needed Pip's tools

| Question | What Pip's own turn said | Gateway spoke | Real answer |
|---|---|---|---|
| Calendar tomorrow | "I'll check your calendars for tomorrow." (not streamed, 14.0 s) | holding line at 8 s, then that sentence | in a background task, about 75 s after the question was sent, not spoken |
| Anything this afternoon | nothing; Nod's turn ended at 12.8 s with no message | holding line only | folded into the same background answer as above |
| Weather tomorrow | the forecast, in its own turn (38.9 s, one tool step) | holding line twice, then the forecast | spoken |
| New emails | "I'll check your inboxes for anything that needs your attention." (15.8 s) | holding line, then that sentence | background task still running when last checked |
| Next meeting | "I'll check when your next meeting is." (20.6 s) | holding line, then that sentence | background task, about 55 s after the question, not spoken |

Observed live: for calendar and email questions Pip replies with a short "I'll check" in the user's turn and starts a separate `task` turn. The task turn's answer arrives later as a new assistant message with `replyToMessageId` (the "I'll check" message) and a `replyTo` object whose `id` is the gateway's own user message id. The gateway finishes when the user turn finishes, so it never sees those answers.

The client-observed figures for these five (8.3 to 9.8 s) are the holding line, not Pip.

## Resources

Gateway container CPU across the call: median 41% (VAD and WebRTC while idle), 90th percentile 138%, peak 235% (Whisper bursts). Memory peaked at 711 MiB. No turn was ignored, dropped or deferred.

## Follow-up check (14:39 to 14:44 UTC)

After background answers were added (commit `88fd74f`), three of the tool questions were sent again on one call: calendar tomorrow, new emails, next meeting. Session `01M9NB3FH1Z8THXBX86VZGEYBS`. The probe waited up to 120 s after each turn for a follow-up turn.

- New emails: Pip said "I'll check" (not streamed, 20 s). The background answer arrived 88.9 s after the question was sent, and the gateway spoke it as a `follow_up` turn. The laptop heard it 90.8 s after the clip ended.
- Calendar tomorrow and next meeting: this time Pip answered directly in its own turn, streamed (8.3 s and about 8 s to first text), so there was nothing to follow up.

Pip chooses between answering directly and handing off to a background task. The same question went both ways on the same day.
