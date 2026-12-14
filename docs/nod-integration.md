# Nod integration: Phase 0 findings

Status: discovery complete for Phase 0. Written 11 Dec 2026.

## Evidence base

- **Deployed Nod:** commit `eb59bce` (4 Dec 2026, "feat(evals): add median cost per scenario…"), `package.json` version `0.1.0`, running as compose project `nod-toby` from `deployment/self-host/compose.yaml` plus a local `compose.override.yaml` (a read-only NAS mount, unrelated to this work). The server container was created 9 Dec 2026 from image `nod-server:local` built 5 Dec 2026. Observed with `docker inspect` and `git log` on the host.
- **Local clone** at `~/Documents/nod-server/nod` is at `4178ac0` (27 Nov 2026), **162 commits behind** the deployment, and does not contain `eb59bce`. Thread, turn and speech code changed substantially in between (`thread.ts`, new `turn-manage.ts`, new `speech-router.ts`, new `card-interactions.ts`). Every citation below is from a `git archive` of `eb59bce` taken read-only from the host. Paths are relative to the Nod repository root.
- **Live observations:** made on the host against `127.0.0.1:4310` on 11 Dec 2026. The token was read into a shell variable from the deployment `.env` and never printed. The raw capture is `spikes/nod-probe/pong-capture-2026-12-11.json`, and the probe script is `spikes/nod-probe/pong.py`.
- **Not used:** Nod has no API reference document. The nearest docs are `docs/src/content/docs/how-it-works/threads-and-turns.md`, `use/channels.mdx`, `trust/approvals.mdx`, `how-it-works/skills.md` and `deploy/configuration.md`.

## Headline findings

1. **There is one thread, and the voice gateway cannot have its own.** Nod keeps exactly one active thread per owner (`src/server/thread.ts:413-428`). There is no create or list endpoint, and a mismatched `threadId` gets 409 (`thread.ts:936-937`). The only way to start a new thread, `POST /api/conversation/reset`, is development-only. Live `/api/configuration` returns `conversationResetEnabled: false`. Telegram and WhatsApp post into the same thread (`src/server/channels.ts:232-238`). Spec amendment 7 (main thread or dedicated voice thread) therefore has only one answer on this build: voice turns join the shared conversation.
2. **Streaming is real but narrow.** `delta` events carry reply text only for the **first** model message of a web turn. They are flushed at sentence ends (`src/runtime/index.ts:548-555, 1649-1650, 1665-1669`). If the model calls a tool first, which Pip did even for "pong", the reply arrives only as a saved message after a `refresh` event. In the live probe no text delta was sent, and "pong" appeared 10.8 s after the POST.
3. **Every chat turn waits about 900 ms before it starts.** This merges bursts of messages (`thread.ts:186-197, 1065-1073`, env `NOD_BURST_COALESCE_MS`, unset on the host). Observed: queued at 45 ms, running by about 1.0 to 1.4 s.
4. **Stop is thread-wide.** `POST /api/thread/stop` cancels every queued, running and waiting turn in every session of the thread, including tasks and background work (`thread.ts:1182-1267`). It cannot be used for barge-in.
5. **No voice flag on text turns.** The `POST /api/messages` schema is strict and has no channel or voice field. The server hard-codes `channel: 'web'` (`src/server/app.ts:1000`).

## Section 6.1 questions

| Question | Finding | Evidence |
|---|---|---|
| Message submission | `POST /api/messages` with JSON. The strict schema has `text` (≤100,000 chars), optional `clientMessageId` (uuid), `threadId` (uuid, must be the active thread), `displayText`, `attachmentIds`, `replyToMessageId`, plus answer fields we must never send (`questionAnswer`, `cardChoice`, `approvalAnswer`). Returns 200 `{threadId, turnId, messageId}` in about 45 ms, **before** any reply. Audio alternative: `POST /api/messages/audio` (multipart; Nod does its own speech-to-text). | `src/server/audio-messages.ts:22-42, 77`; `app.ts:930-1020`; `src/shared/contracts.ts:79-87`. Live: 200 in 44.9 ms, `messageId == clientMessageId`. |
| Authentication | `Authorization: Bearer <NOD_AUTH_TOKEN>` (or the `nod-access-<port>` cookie set by `POST /api/access`). The `Host` header must equal the `NOD_PUBLIC_URL` host, and any `Origin` must match. Single user: `ownerId` is the constant `local-development`. No per-channel identity for web. | `src/server/access.ts:39-61, 81-161`; `src/server/config.ts:9-11`. Live: `/api/health` 200 with token and correct Host, 401 without token, 403 with the wrong Host. |
| Session management | One active thread per owner, created lazily, UUID id, read from `GET /api/state`. No create or list API. `/clear` keeps the thread but resets the transcript boundary. `/api/conversation/reset` is disabled in production. The main chat's session id equals the thread id; tasks and schedules run in their own sessions. | `thread.ts:413-428, 936-937, 1326-1384`; `app.ts:733-749`; docs `threads-and-turns.md:10-16, 104`. Live: `conversationResetEnabled: false`; the POST's `threadId` matched `/api/state`. |
| Response retrieval | Event-driven plus fetch. `GET /api/events` (SSE) tells the client something changed. The reply itself is read from `GET /api/state` (last 150 messages, last 50 turns). A turn is finished when its `status` leaves `queued`/`running`. | `app.ts:536-600, 1030-1074`; `src/server/events.ts`. Live: status went queued, then running, then succeeded; the reply was visible in state after the `refresh` at 10.8 s. |
| Streaming | Partial. SSE `data:` lines only (no `event:`/`id:`), with types `refresh`, `delta {threadId, turnId, text, streamId, done}`, `activity`, `trace`, plus `: keepalive` every 15 s. Deltas are web channel and foreground only, flushed at `[.!?\n]`, and only for the turn's first model message (or after folded-in queued messages). A reply from a later model step, or via the `send_message` tool, is not streamed. No `Last-Event-ID`; on reconnect the client gets `refresh` and refetches. No server-side thread filter; every connection gets every owner event. | `src/runtime/index.ts:405, 444, 546-575, 1610-1676`; `thread.ts:2992-2995`; `src/runtime/tools.ts:1531-1557`. Live: one empty `done` delta at 7.4 s (streamId of the tool-call step); "pong" was saved with a different streamId at 10.8 s and never streamed. |
| Cancellation | `POST /api/thread/stop` (no body, `{ok:true}`) aborts the LLM call and passes the abort signal to tools, but for **all** work in the thread. The docs say Stop "can't undo an external action that already started"; an interrupted approved action becomes `uncertain`. There is no per-turn cancel for chat turns; `POST /api/tasks/:id/stop` exists for tasks. **Not safe for barge-in.** | `app.ts:1022-1029`; `thread.ts:1182-1267`; `src/server/turn-cancellation.ts:19-21`; `src/server/approvals.ts:370, 1094`; docs `threads-and-turns.md:66, 148`. Not exercised live (deliberately). |
| Tool execution | Progress appears only as `activity` events (items with `doing: queued|model|tool`, `title`, `step`) and the turn `status`. An approval pauses the turn (`status: waiting`, `waiting_reason: approval`) and adds a `Message.approval` object, visible only by refetching state. Questions (`ask_user`) pause with `waiting_reason: question` and may carry `answerChoices` or a card interaction. | `src/runtime/index.ts:525-545`; `contracts.ts:34-101`; `src/server/card-interactions.ts`. Live: four `activity` events during the pong turn. |
| Errors | `{error, retryable?, code?}`. Zod failures give 400 "Check the supplied values."; 401 no token; 403 host, origin or cross-site; 409 for a wrong `threadId`, a reused `clientMessageId` with a different payload, or a question no longer open (`question_unavailable`); 429 above 120 per minute on message routes; 503 `model_required`. Nod never retries turns or tool calls itself; model requests retry up to 3 times. | `app.ts:126-129, 441-474`; `access.ts`; `thread.ts:937-965, 1140-1143`; docs `threads-and-turns.md:152`. |
| Concurrency | Never rejected. A second message queues as its own turn. At most one running turn per session (`claimTurns`). A running chat turn absorbs queued messages from the same channel after each model step ("steering"); the absorbed message's turn is marked `succeeded` and its message re-pointed to the running turn. Idempotency: resending the same `clientMessageId` with an identical payload returns the original ids. | `thread.ts:937-965, 1906-1965, 2029-2067, 3117-3145`. |
| Memory | Owner-wide, shared across channels, tasks and threads (`memory/MEMORY.md` in object storage). Each turn gets the last 30 thread messages after the restart boundary, a memory brief, related-conversation recall, preferences (including `rules`), skills and connected apps. Voice turns would see, and be seen by, Telegram and WhatsApp context. | `src/server/memory.ts:39, 84-110`; `thread.ts:2165-2296`; docs `use/channels.mdx:10`. |

## Approvals and questions (hard rule 3)

- An approval is answered only by `POST /api/messages` with `approvalAnswer` + `replyToMessageId` (web), Telegram inline buttons, or a WhatsApp reply. **Free-text yes or no in any channel is interpreted by a model** (`approvals.ts:903-916, 930-999`). So a voice transcript "yes" sent as plain text while an approval is pending could be read as consent by Nod itself, even though the gateway never sends `approvalAnswer`.
- Which approval free text answers: the one on the message in `replyToMessageId`, else the one on the newest assistant message in the thread (`approvals.ts` `confirmationFor`, about lines 863-878). Older pending approvals are not affected.
- Gateway requirement (ADR-001, revised 14 Dec 2026): before sending a voice turn, read `/api/state`. If the newest assistant message carries a pending `approval`, do not forward the transcript. Speak a line naming it instead ("Pip's waiting for you to approve \"Start booking\" in Telegram or the Nod app"). Pending questions are not blocked. Toby chose to answer them by voice as plain text, which Nod treats as the reply (docs `threads-and-turns.md:94`).

## Speakable replies without changing Nod's code

Options, from least to most invasive:

1. **Per-turn instruction in `text`, clean `displayText` for the UI.** `POST /api/messages` accepts `displayText`. The web UI shows it in place of `text` for user messages (`src/web/components/message.tsx:432`). The model receives `text` (inference from `thread.ts` history queries selecting `m.text`; to confirm in Phase 1). The gateway can send `text = "[Voice call: reply in one to three short spoken sentences, no lists, links, markdown or emoji] " + transcript` and `displayText = transcript`. No Nod configuration changes. Cost: the instruction sits in history and counts against context; Telegram and WhatsApp history readers see `text` (inference).
2. **Standing rule in `preferences.rules`** (≤4000 chars, injected into every request as `rules`, `src/runtime/prompt.ts:343`). A rule such as "When a message starts with [voice], answer in one to three short spoken sentences…" lets the gateway send just a short marker. It is set via `PATCH /api/preferences {rules}`, which **replaces** the whole string, guarded by an optimistic check (`src/server/preferences.ts:125-151`), or by asking Pip in chat. This changes Nod user settings, so **Toby must do it or approve it**. Existing rules must be preserved.
3. **A learned skill.** Pip writes skills with `skill_save`; over HTTP they can only be edited or deleted, not created (`src/server/personal.ts:384-409`, max 40 in `learned-skills.ts:16`). Selection is model-driven, so it is less reliable than a rule.
4. **Built-in guide** (`src/runtime/skills/<name>/SKILL.md`). Needs an image rebuild. Out of bounds under hard rule 4.

Recommendation: option 1 for Phase 1 (no Nod changes), with option 2 as a Toby-owned improvement once a marker wording is settled. Gateway-side formatting stripping stays as the fallback (spec amendment 6).

## Nod's own speech

`src/providers/local-speech/` runs transformers.js (`@huggingface/transformers` 4.3.2, ONNX q8 on CPU) in a forked worker. It uses `onnx-community/whisper-base` and `onnx-community/Kokoro-82M-v1.0-ONNX` (`model_quantized.onnx`), with 13 voices including `bf_emma` and `bm_george` (`models.ts`; `src/shared/speech.ts:10-24`). There is no general speech-to-text or text-to-speech HTTP route. Speech-to-text runs only inside `/api/messages/audio`; `/api/speech/preview` speaks a fixed sentence. A gateway using Kokoro `bf_emma` via kokoro-onnx would use the same weights family and voice as Nod's voice notes, keeping one voice for Pip.

## Live probe: pong

`spikes/nod-probe/pong.py`, run on the host 11 Dec 2026 18:05:36 UTC. Times are monotonic ms after the POST was sent.

| ms | Event |
|---:|---|
| 45 | POST returned 200 `{threadId, turnId, messageId}`; SSE `refresh` |
| 303 | `activity` |
| 492 | first state poll: turn `queued` |
| 1009, 1072 | `refresh` ×2 (turn claimed and started, after the 900 ms coalescing wait) |
| 1264, 1578, 3677 | `activity` |
| 1366 | state poll: `running` |
| 7409 | `delta {text:"", done:true}` for streamId `9e86…` (first model step, a tool call) |
| 7710 | `activity` |
| 10827, 10903 | `refresh` ×2 (reply saved, turn finished) |
| 11268 | state poll: `succeeded`; assistant message "pong", streamId `6ddb…` |

The turn's own record gives 10.84 s from `createdAt` to `finishedAt`. Model: `openai` / `gpt-6.2-sol` (from `/api/configuration`). One sample only, with no load control; not a latency baseline.

Not determined: which tool the first step called. `GET /api/turns/:id/trace` is registered only with dev tools on (`src/server/composition.ts:2807-2812`) and returns 404 here.

## Implications for the adapter (feeds ADR-001)

- `capabilities.streaming` is "sometimes". The adapter must handle both paths: sentence deltas when they come, and the full message from `/api/state` after `refresh`. Time to first token (spec 8.3 `nod.response.first_token`) must be recorded as absent when no delta arrives, not zero.
- `capabilities.cancellation = False` for barge-in. Barge-in stops local playback only; Nod's turn runs to completion. A follow-up utterance is queued and may be folded into the running turn by steering.
- The adapter always sends a fresh `clientMessageId` per utterance and never retries with a new one. Retrying with the same id and payload is safe.
- The adapter must read `/api/state` for approvals and questions before each send (see above).
- One SSE connection per gateway, filtered client-side by `threadId` and `turnId`.
- The 900 ms coalescing wait and the tool-first behaviour dominate latency. The spec's 2 s target looks unreachable with Nod as configured; one sample, so Phase 1 must measure properly.

## Background answers (Phase 1 latency run, 12 Dec 2026)

Observed live with read-only `GET /api/state` (details in `docs/phase-1/latency-run.md`):

- For calendar and email questions Pip replied in the user's own turn with a short "I'll check …" and started a separate turn with `source: "task"`.
- The task's answer arrived 55 to 75 s after the question, as a new assistant message in the task turn. It carried `replyToMessageId` (the "I'll check" message) and a `replyTo` object whose `id` is the user message the gateway sent.
- Once, Pip's user turn ended with no message at all, and the answer to that question came in a task turn's message linked the same way.

Decision (Toby, 12 Dec 2026): speak these on the call. The adapter's `follow_ups()` watches for assistant messages whose `replyTo.id` is a message sent on the current call. The turn processor speaks each one as its own turn (outcome `follow_up`) as soon as no other turn is in progress. A pending approval in a follow-up is announced, not read out. Answers that arrive after the call has ended stay in the chat only.
