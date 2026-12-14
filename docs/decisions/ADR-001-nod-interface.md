# ADR-001: Nod interface for voice turns

Status: Accepted (12 Dec 2026, Toby). Proposed 11 Dec 2026.

## Context

The gateway must send each user utterance to Nod and speak Pip's reply. Hard rules: Nod is the only intelligence layer, no approvals by voice, no changes to the Nod deployment. Phase 0 findings are in `docs/nod-integration.md`. The points that shape this decision:

- `POST /api/messages` is the supported text-turn route. It returns ids at once; the reply arrives later.
- `GET /api/events` (SSE) streams reply text only for the first model message of a turn. Pip often calls a tool first, and then nothing streams (observed live with "pong").
- There is one shared thread for web, Telegram and WhatsApp, and no way to create another in production.
- `POST /api/thread/stop` cancels all work in the thread, including tasks.
- Free-text "yes" is interpreted by Nod's model as an approval answer when one is pending.

## Options

1. **Text turns via `POST /api/messages` + SSE + `/api/state`.** The gateway does speech-to-text and text-to-speech; Nod sees text.
2. **Audio turns via `POST /api/messages/audio`.** Nod does its own speech-to-text (Whisper base) and, with `speechReply`, its own text-to-speech. This marks the turn as voice inside Nod. But it adds an upload and encode step, gives no control over the speech-to-text model, and audio replies are not streamed.
3. **Direct database access or browser automation.** Rejected by spec 6.1.

## Decision

Option 1:

- **Send:** `POST /api/messages` with `{text, displayText, clientMessageId, threadId}`, where `threadId` is the current active thread read from `/api/state`. Never send `approvalAnswer`, `questionAnswer` or `cardChoice`.
- **Receive:** hold one SSE connection to `/api/events`. Feed `delta` events for our `turnId` to the sentence segmenter when they come. After each `refresh`, read `/api/state`. Take the turn's final assistant messages once its status leaves `queued`/`running`, and speak any text not already spoken from deltas.
- **Approval guard:** before sending, read `/api/state`. If the newest assistant message carries a pending approval, do not forward the utterance; speak a redirect to Telegram or the web app that names the approval instead. Revised 14 Dec 2026 (Toby): the guard first blocked on a pending approval anywhere, which locked voice out behind an old, unrelated approval. Nod reads free text as an approval answer only for the approval on the newest assistant message, or on the message replied to, and the gateway never sets a reply (`src/server/approvals.ts`, `confirmationFor` and `answerChat`, read at commit 4178ac0). Pending questions, with or without `answerChoices`, are not blocked: the utterance goes as plain text and Nod treats it as the reply (docs `threads-and-turns.md:94`). Toby's decision, 12 Dec 2026.
- **No Nod cancellation on barge-in.** Barge-in stops local playback and clears queued audio. Never call `/api/thread/stop` automatically. A manual "stop Pip" control, if ever added, must say it stops all of Pip's work.
- **Idempotency:** one fresh `clientMessageId` (UUIDv4) per committed utterance. A transport retry reuses the same id and payload; the gateway never re-sends with a new id.
- **Speakable replies:** per-turn instruction prefix in `text`, clean transcript with a voice marker in `displayText` (nod-integration.md, option 1). No standing rule in Nod preferences. Phase 1 must confirm with one test turn that the web app shows `displayText` (currently an inference from source).
- **Thread:** voice uses the main shared thread. Toby accepted this on 12 Dec 2026.
- **Coalescing wait:** `NOD_BURST_COALESCE_MS` stays at its current value. Revisit after Phase 1 measures real turns.
- **Adapter capabilities:** `streaming=True` (partial: first model message only), `cancellation=False`, `progress_events=True` (coarse `activity`).

## Consequences

- Voice turns are part of the shared conversation. They appear in the web app, are visible to Telegram and WhatsApp context, and share memory. Spec amendment 7 is settled by Nod's design, and Toby accepted it.
- First audio will often wait for the full reply. Expected latency is dominated by Nod (900 ms coalescing wait plus model and tool steps), not by speech processing. Phase 1 must measure this before any go or no-go on latency.
- The adapter depends on undocumented internal web-client routes (`/api/state`, the SSE payloads). These are stable enough to use but not a published API, so contract tests must pin the observed shapes, and each Nod upgrade needs a re-check.
- The approval guard needs `/api/state` parsing of pending `approval` objects, covered by an acceptance test (spec amendment 5). A second test must show that a pending question does not trigger the guard.
- A background task can raise an approval mid-call. Voice is blocked while that approval is on the newest assistant message, and frees up once Pip posts anything newer or Toby answers it in Telegram or the web app.
- If a later Nod widens which approval a plain message answers, this guard must widen with it.
