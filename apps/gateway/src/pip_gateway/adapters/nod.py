"""Nod adapter (ADR-001). Every claim about Nod cites Nod commit eb59bce.

Send: `POST /api/messages` with `text`, `displayText`, `clientMessageId`,
`threadId` (app.ts:930-1020). Never `approvalAnswer`, `questionAnswer` or
`cardChoice` (hard rule 3).

Receive: one SSE connection to `GET /api/events` (events.ts) carrying
`refresh`, `delta {turnId, streamId, text, done}` and `activity {items}`,
plus `GET /api/state` for saved messages and turn status (app.ts:536-600).
Deltas exist only for a turn's first model message (runtime/index.ts:546-575),
so saved messages that never streamed are spoken when they appear.

Guard: before sending, if any message in state carries an approval in state
`pending`, the utterance is not sent, because Nod reads free-text yes or no
as an approval answer (approvals.ts:903-999).
"""

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Set as AbstractSet
from dataclasses import dataclass, field

import httpx

from pip_gateway.adapters.base import (
    AdapterCapabilities,
    Blocked,
    Completed,
    Deferred,
    Failed,
    FollowUp,
    Progress,
    ReplyEvent,
    Running,
    Submitted,
    TextDelta,
    UserMessage,
)
from pip_gateway.ids import new_request_id

log = logging.getLogger(__name__)

VOICE_INSTRUCTION = (
    "[Voice call: this was spoken and will be answered out loud. Reply in one to three short "
    "spoken sentences. No lists, headings, links, markdown or emoji.]"
)
DISPLAY_MARKER = "🎙️ "

APPROVAL_PENDING_NOTICE = (
    "There's an approval waiting in Telegram or the Nod app. Deal with that and I'll carry on."
)
NAMED_APPROVAL_NOTICE = (
    "Pip's waiting for you to approve \"{title}\" in Telegram or the Nod app. Deal with that and I'll carry on."
)
APPROVAL_REQUESTED_NOTICE = "That needs your approval. You'll find it in Telegram or the Nod app."
TIMEOUT_NOTICE = "Pip's still working on that. The answer will be in the chat."
FAILED_NOTICE = "Sorry, Pip couldn't finish that one."
CANCELLED_NOTICE = "Pip stopped that request."
UNREACHABLE_NOTICE = "Sorry, I couldn't reach Pip just now. Try again in a moment."

FINISHED = {"succeeded", "failed", "cancelled", "waiting"}


class NodError(Exception):
    def __init__(self, code: str, detail: str, retryable: bool) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.retryable = retryable


def compose_text(transcript: str) -> tuple[str, str]:
    """Return (`text` for the model, `displayText` for the app)."""
    return f"{VOICE_INSTRUCTION}\n{transcript}", f"{DISPLAY_MARKER}{transcript}"


def blocking_approval(state: dict) -> dict | None:
    """The pending approval a plain message could be read as answering, if any.

    Nod reads free text as an approval answer only for the approval on the
    newest assistant message, or on the message it replies to; the gateway
    never sets a reply (approvals.ts `confirmationFor`, `answerChat`). An
    older approval stays out of the way (ADR-001, revised 14 Dec 2026).
    """
    assistant = [m for m in state.get("messages", []) if m.get("role") == "assistant"]
    if not assistant:
        return None
    newest = max(assistant, key=lambda m: m.get("createdAt") or "")
    approval = newest.get("approval") or {}
    return approval if approval.get("state") == "pending" else None


def approval_notice(approval: dict) -> str:
    title = str(approval.get("title") or "").strip()
    return NAMED_APPROVAL_NOTICE.format(title=title) if title else APPROVAL_PENDING_NOTICE


def parse_sse_line(line: str) -> dict | None:
    """Nod sends `data:` lines only, plus `: keepalive` comments (events.ts, app.ts:1030-1074)."""
    if not line.startswith("data:"):
        return None
    try:
        payload = json.loads(line[5:].strip())
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


@dataclass(eq=False)
class _Listener:
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)


class NodAdapter:
    name = "nod"
    version = "1"
    capabilities = AdapterCapabilities(streaming=True, cancellation=False, progress_events=True)

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        host_header: str,
        reply_timeout_s: float = 120.0,
        poll_interval_s: float = 2.0,
        follow_up_poll_s: float = 10.0,
        http: httpx.AsyncClient | None = None,
        listen_events: bool = True,
    ) -> None:
        headers = {"Authorization": f"Bearer {token}", "Host": host_header, "Accept": "application/json"}
        self._http = http or httpx.AsyncClient(base_url=base_url, headers=headers,
                                               timeout=httpx.Timeout(15.0, read=30.0))
        if http is not None:
            self._http.headers.update(headers)
        self._reply_timeout_s = reply_timeout_s
        self._poll_interval_s = poll_interval_s
        self._follow_up_poll_s = follow_up_poll_s
        self._listen_events = listen_events
        self._listeners: set[_Listener] = set()
        self._sse_task: asyncio.Task | None = None

    # Lifecycle

    async def connect(self) -> None:
        if self._listen_events and self._sse_task is None:
            self._sse_task = asyncio.create_task(self._sse_loop(), name="nod-sse")

    async def close(self) -> None:
        if self._sse_task is not None:
            self._sse_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sse_task
            self._sse_task = None
        await self._http.aclose()

    async def health_check(self) -> bool:
        try:
            return (await self._http.get("/api/health")).status_code == 200
        except httpx.HTTPError:
            return False

    async def create_session(self, user_id: str) -> str:
        return (await self._get_state())["threadId"]

    async def recent_messages(self, count: int) -> list[tuple[str, str]]:
        """The last few chat messages as (role, text), for the front model's context (ADR-005).

        Read-only. The voice instruction is stripped from gateway messages, and
        long messages are cut, so only what Toby and Pip actually said is used.
        """
        state = await self._get_state()
        messages = state.get("messages", [])
        # Leave out voice calls (messages the gateway sent, and Pip's replies to them):
        # the front model gets the typed conversation, not old calls or test runs.
        voice_ids = {m["id"] for m in messages if (m.get("displayText") or "").startswith(DISPLAY_MARKER)}
        voice_turns = {m.get("turnId") for m in messages if m["id"] in voice_ids}
        out: list[tuple[str, str]] = []
        for m in messages:
            role = m.get("role")
            if role not in ("user", "assistant") or m["id"] in voice_ids or m.get("turnId") in voice_turns:
                continue
            if (m.get("replyTo") or {}).get("id") in voice_ids:
                continue
            text = (m.get("text") or "").removeprefix(VOICE_INSTRUCTION).strip()
            if text:
                out.append((role, text[:400]))
        return out[-count:]

    async def post_note(self, text: str, display: str) -> None:
        """Post a message to the main thread without waiting for Pip's reply (call summaries)."""
        state = await self._get_state()
        body = {"text": text, "displayText": display, "clientMessageId": new_request_id(),
                "threadId": state["threadId"]}
        resp = await self._http.post("/api/messages", json=body)
        if resp.status_code != 200:
            raise NodError(f"http_{resp.status_code}", _error_text(resp), retryable=False)

    async def cancel(self, request_id: str) -> bool:
        # Nod's only chat stop is thread-wide (thread.ts:1182-1267). Never used.
        return False

    # Events

    async def _sse_loop(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with self._http.stream("GET", "/api/events", headers={"Accept": "text/event-stream"},
                                             timeout=httpx.Timeout(15.0, read=None)) as resp:
                    resp.raise_for_status()
                    backoff = 1.0
                    # Nod has no replay (no Last-Event-ID); treat reconnect as a refresh.
                    self.dispatch({"type": "refresh"})
                    async for line in resp.aiter_lines():
                        if (event := parse_sse_line(line)) is not None:
                            self.dispatch(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("nod events stream dropped: %s; retrying in %.0f s", exc, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    def dispatch(self, event: dict) -> None:
        for listener in list(self._listeners):
            listener.queue.put_nowait(event)

    # HTTP

    async def _get_state(self) -> dict:
        try:
            resp = await self._http.get("/api/state")
        except httpx.HTTPError as exc:
            raise NodError("unreachable", str(exc), retryable=True) from exc
        if resp.status_code != 200:
            raise NodError(f"http_{resp.status_code}", _error_text(resp), retryable=resp.status_code >= 500)
        return resp.json()

    async def _post_message(self, message: UserMessage, thread_id: str) -> dict:
        text, display = compose_text(message.text)
        body = {"text": text, "displayText": display, "clientMessageId": message.request_id, "threadId": thread_id}
        last_error: NodError | None = None
        # Resending the same clientMessageId and payload returns the original ids
        # (thread.ts:937-965), so retrying a lost response cannot start a second turn.
        for attempt in range(3):
            try:
                resp = await self._http.post("/api/messages", json=body)
            except httpx.HTTPError as exc:
                last_error = NodError("unreachable", str(exc), retryable=True)
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            if resp.status_code == 200:
                return resp.json()
            last_error = NodError(f"http_{resp.status_code}", _error_text(resp), retryable=resp.status_code >= 500)
            if resp.status_code < 500:
                break
            await asyncio.sleep(0.5 * (attempt + 1))
        assert last_error is not None
        raise last_error

    # The reply

    async def respond(self, session_id: str, message: UserMessage) -> AsyncIterator[ReplyEvent]:
        listener = _Listener()
        self._listeners.add(listener)
        try:
            async for event in self._respond(message, listener):
                yield event
        finally:
            self._listeners.discard(listener)

    async def _respond(self, message: UserMessage, listener: _Listener) -> AsyncIterator[ReplyEvent]:
        try:
            state = await self._get_state()
        except NodError as exc:
            yield Failed(code=exc.code, detail=exc.detail, retryable=False, spoken_notice=UNREACHABLE_NOTICE)
            return
        if (approval := blocking_approval(state)) is not None:
            yield Blocked(reason="approval_pending", spoken_notice=approval_notice(approval))
            return

        try:
            submitted = await self._post_message(message, state["threadId"])
        except NodError as exc:
            yield Failed(code=exc.code, detail=exc.detail, retryable=False, spoken_notice=UNREACHABLE_NOTICE)
            return
        tracker = _ReplyTracker(message_id=submitted["messageId"], turn_id=submitted["turnId"])
        yield Submitted(assistant_turn_id=submitted["turnId"], assistant_message_id=submitted["messageId"])

        deadline = time.monotonic() + self._reply_timeout_s
        next_poll = time.monotonic() + self._poll_interval_s
        while True:
            now = time.monotonic()
            if now >= deadline:
                yield Deferred(waited_s=self._reply_timeout_s, spoken_notice=TIMEOUT_NOTICE)
                return
            try:
                event = await asyncio.wait_for(listener.queue.get(), timeout=max(0.05, min(next_poll, deadline) - now))
            except TimeoutError:
                event = {"type": "poll"}

            kind = event.get("type")
            if kind == "delta":
                for out in tracker.on_delta(event):
                    yield out
                continue
            if kind == "activity":
                for out in tracker.on_activity(event):
                    yield out
                continue
            if kind not in ("refresh", "poll"):
                continue

            next_poll = time.monotonic() + self._poll_interval_s
            try:
                state = await self._get_state()
            except NodError as exc:
                log.warning("nod state read failed: %s", exc)
                continue
            for out in tracker.on_state(state):
                yield out
            if tracker.finished:
                return


    # Follow-ups

    async def follow_ups(self, message_ids: AbstractSet[str]) -> AsyncIterator[FollowUp]:
        # A background task's answer is a new assistant message whose `replyTo.id`
        # is the user message it answers (observed live, docs/phase-1/latency-run.md).
        listener = _Listener()
        self._listeners.add(listener)
        seen: set[str] = set()
        try:
            while True:
                try:
                    event = await asyncio.wait_for(listener.queue.get(), timeout=self._follow_up_poll_s)
                except TimeoutError:
                    event = {"type": "poll"}
                if event.get("type") not in ("refresh", "poll") or not message_ids:
                    continue
                try:
                    state = await self._get_state()
                except NodError as exc:
                    log.warning("nod state read failed: %s", exc)
                    continue
                for m in state.get("messages", []):
                    reply_to = (m.get("replyTo") or {}).get("id")
                    if m.get("role") != "assistant" or reply_to not in message_ids or m["id"] in seen:
                        continue
                    seen.add(m["id"])
                    if (m.get("approval") or {}).get("state") == "pending":
                        text = APPROVAL_REQUESTED_NOTICE
                    else:
                        text = m.get("text") or ""
                    if text.strip():
                        yield FollowUp(text=text, reply_to_message_id=reply_to, assistant_message_id=m["id"])
        finally:
            self._listeners.discard(listener)


class _ReplyTracker:
    """Turns Nod's events and state snapshots into ordered, non-repeating reply events."""

    def __init__(self, *, message_id: str, turn_id: str) -> None:
        self.message_id = message_id
        self.turn_ids = {turn_id}
        self.user_created_at: str | None = None
        self.running = False
        self.finished = False
        self.streamed: dict[str, str] = {}  # streamId -> text already spoken
        self.spoken_messages: set[str] = set()
        self.delta_count = 0
        self.tool_steps: set[str] = set()
        self.char_count = 0
        self.last_doing: dict[str, str] = {}

    def _started(self) -> list[ReplyEvent]:
        if self.running:
            return []
        self.running = True
        return [Running()]

    def on_delta(self, event: dict) -> list[ReplyEvent]:
        if event.get("turnId") not in self.turn_ids or not event.get("text"):
            return []
        stream_id = event.get("streamId") or ""
        self.streamed[stream_id] = self.streamed.get(stream_id, "") + event["text"]
        self.delta_count += 1
        self.char_count += len(event["text"])
        return [*self._started(), TextDelta(text=event["text"], source="stream")]

    def on_activity(self, event: dict) -> list[ReplyEvent]:
        out: list[ReplyEvent] = []
        for item in event.get("items") or []:
            if item.get("turnId") not in self.turn_ids or item.get("background"):
                continue
            doing = item.get("doing")
            if doing in ("model", "tool"):
                out += self._started()
            key = f"{item.get('step')}|{item.get('tool')}"
            if doing == "tool":
                self.tool_steps.add(key)
            if self.last_doing.get(key) != doing:
                self.last_doing[key] = doing
                if doing in ("model", "tool"):
                    out.append(Progress(kind=doing, title=item.get("title") or ""))
        return out

    def on_state(self, state: dict) -> list[ReplyEvent]:
        messages = state.get("messages", [])
        mine = next((m for m in messages if m.get("id") == self.message_id), None)
        if mine is not None:
            self.user_created_at = mine.get("createdAt")
            # A queued message can be folded into an already running turn
            # (steering, thread.ts:2029-2067); follow it to that turn.
            if mine.get("turnId"):
                self.turn_ids.add(mine["turnId"])
            effective_turn = mine.get("turnId")
        else:
            effective_turn = None

        out: list[ReplyEvent] = []
        turns = {t["id"]: t for t in state.get("turns", [])}
        statuses = [turns[t]["status"] for t in self.turn_ids if t in turns]
        if any(s != "queued" for s in statuses):
            out += self._started()

        approval_requested = False
        for m in messages:
            if m.get("role") != "assistant" or m.get("turnId") not in self.turn_ids:
                continue
            if self.user_created_at and m.get("createdAt", "") < self.user_created_at:
                continue
            if m["id"] in self.spoken_messages:
                continue
            self.spoken_messages.add(m["id"])
            if (m.get("approval") or {}).get("state") == "pending":
                approval_requested = True
                continue
            text = m.get("text") or ""
            already = self.streamed.get(m.get("streamId") or "", "")
            if already and text.startswith(already):
                text = text[len(already):]
            elif already:
                text = ""  # streamed text differs from the saved text; do not repeat it
            if text.strip():
                self.char_count += len(text)
                out.append(TextDelta(text=text, source="final"))
        if approval_requested:
            out.append(TextDelta(text=" " + APPROVAL_REQUESTED_NOTICE, source="final"))

        turn = turns.get(effective_turn) if effective_turn else None
        if turn is None or turn.get("status") not in FINISHED:
            return out
        self.finished = True
        status = turn["status"]
        if status == "failed":
            out.append(Failed(code="nod_turn_failed", detail=(turn.get("error") or "")[:500], retryable=False,
                              spoken_notice=FAILED_NOTICE))
        elif status == "cancelled":
            out.append(Failed(code="nod_turn_cancelled", detail="", retryable=False, spoken_notice=CANCELLED_NOTICE))
        else:
            out.append(Completed(streamed=self.delta_count > 0, delta_count=self.delta_count,
                                 tool_steps=len(self.tool_steps), char_count=self.char_count))
        return out


def _error_text(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        return str(body.get("error") or body)[:300]
    except ValueError:
        return resp.text[:300]
