"""Per-call front adapter (ADR-005).

The fast front model answers every turn. When it calls `ask_pip`, its short
"let me check" line is spoken at once and the request goes to Nod in the
background, through the ordinary Nod adapter (approval guard included).
Nod's answer, and any later background answer, goes back into the front
model's conversation and comes out as a retold follow-up.

A request stays open until an answer to it has been spoken: Nod often
replies "I'll check" first and answers minutes later (14 Dec). While any
request is open the call page shows Pip working, and a short reminder is
spoken now and then so the silence never looks like nothing happening.

If the front model fails, the turn falls back to sending the words straight
to Nod, and Nod's answer is spoken as written.
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Set as AbstractSet
from dataclasses import dataclass, field

from pip_gateway.adapters.base import (
    AdapterCapabilities,
    AssistantAdapter,
    Blocked,
    Completed,
    Deferred,
    Failed,
    FollowUp,
    Progress,
    ReplyEvent,
    Submitted,
    TextDelta,
    UserMessage,
)
from pip_gateway.adapters.front_model import FrontDone, FrontModel, FrontModelError, TextChunk, ToolCall
from pip_gateway.adapters.front_prompt import TOOLS, result_message, system_prompt
from pip_gateway.ids import new_id, new_request_id
from pip_gateway.telemetry import events as ev
from pip_gateway.telemetry.store import Telemetry

log = logging.getLogger(__name__)

SKIP = "SKIP"
FALLBACK_NOTICE = "Bear with me, I'm checking properly."
STILL_WAITING = "Still working on it. I'll tell you as soon as I have it."
STILL_ON_IT = "I'm still on it. I'll tell you as soon as I have it."
NOT_CAUGHT = "Sorry, I didn't catch that. Could you say it again?"
UNREACHABLE = "Sorry, I couldn't get to that just now."


@dataclass
class _Job:
    request: str
    started_ns: int
    nod_message_id: str | None = None


@dataclass
class FrontAdapter:
    front: FrontModel
    nod: AssistantAdapter
    telemetry: Telemetry
    session_id: str
    configuration_id: str
    guide: str = ""
    recent_chat_count: int = 6
    words: str = ""  # the word-list briefing for the front model
    still_waiting_s: float = 20.0  # first reminder while a request is open
    remind_every_s: float = 45.0
    max_reminders: int = 3
    open_for_s: float = 600.0  # stop treating a request as in progress after this long
    name: str = "front"
    version: str = "1"
    capabilities: AdapterCapabilities = field(
        default_factory=lambda: AdapterCapabilities(streaming=True, cancellation=False, progress_events=True))
    _messages: list[dict] = field(default_factory=list)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _results: asyncio.Queue = field(default_factory=asyncio.Queue)  # (job id, request, text, verbatim)
    _jobs: dict[str, _Job] = field(default_factory=dict)  # open: no answer to them spoken yet
    _last_reminder_ns: int = 0
    _nod_session: str | None = None
    _tasks: set[asyncio.Task] = field(default_factory=set)
    _nod_ids: set[str] = field(default_factory=set)  # Nod message ids sent on this call
    _front_only_turns: int = 0
    _interrupted: bool = False
    _handoffs: int = 0

    # AssistantAdapter

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()

    async def health_check(self) -> bool:
        return True

    async def create_session(self, user_id: str) -> str:
        self._nod_session = await self.nod.create_session(user_id)
        recent: list[tuple[str, str]] = []
        recent_messages = getattr(self.nod, "recent_messages", None)
        if recent_messages is not None:
            try:
                recent = await recent_messages(self.recent_chat_count)
            except Exception as exc:  # context is a nicety; the call goes on without it
                log.warning("could not read recent chat: %s", exc)
        self._messages = [{"role": "system",
                           "content": system_prompt(guide=self.guide, recent_chat=recent, words=self.words)}]
        self._spawn(self._watch_nod_follow_ups())
        return f"front-{self.session_id}"

    async def cancel(self, request_id: str) -> bool:
        return False

    async def respond(self, session_id: str, message: UserMessage) -> AsyncIterator[ReplyEvent]:
        yield Submitted(assistant_turn_id=None, assistant_message_id=None)
        async with self._lock:
            text = message.text
            if self._interrupted:
                self._interrupted = False
                text = f"(Toby cut in while you were speaking, so he may not have heard the end of your last reply.)\n{text}"
            self._messages.append({"role": "user", "content": text})
            try:
                handed_off = spoke = False
                async for event in self._generate():
                    if isinstance(event, ToolCall):
                        handed_off = True
                        yield Progress(kind="tool", title="ask_pip")
                    else:
                        spoke = spoke or bool(event.text.strip())
                        yield event
                if not spoke and not handed_off:
                    # The model kept quiet (SKIP, or nothing); Toby must always get an answer.
                    yield TextDelta(text=STILL_ON_IT if self._jobs else NOT_CAUGHT, source="final")
            except FrontModelError as exc:
                self._emit(ev.ERROR_OCCURRED, component="front", error_type="front_model", detail=str(exc)[:300],
                           retryable=True)
                self._messages.pop()  # the turn goes to Nod instead
                self._start_job(message.text, verbatim=True)
                yield TextDelta(text=FALLBACK_NOTICE, source="final")
                handed_off = True
        if not handed_off:
            self._front_only_turns += 1
        yield Completed(streamed=True, delta_count=0, tool_steps=int(handed_off), char_count=0)

    def on_interrupted(self) -> None:
        """The turn processor cut Pip off; tell the model on the next turn."""
        self._interrupted = True

    @property
    def pending_work(self) -> int:
        """Requests Pip is still working on, for the call page."""
        cutoff = time.monotonic_ns() - int(self.open_for_s * 1e9)
        return sum(1 for job in self._jobs.values() if job.started_ns > cutoff)

    async def follow_ups(self, message_ids: AbstractSet[str]) -> AsyncIterator[FollowUp]:
        while True:
            job_id, request, text, verbatim = await self._results.get()
            if text is None:  # still-working reminder
                if self.pending_work:
                    yield FollowUp(text=STILL_WAITING, reply_to_message_id="", assistant_message_id=new_id())
                continue
            spoken = text if verbatim else await self._retell(request, text)
            if spoken:
                self._jobs.pop(job_id, None)  # answered
                yield FollowUp(text=spoken, reply_to_message_id="", assistant_message_id=new_id())

    # Front model

    async def _generate(self) -> AsyncIterator[TextDelta | ToolCall]:
        """One front-model reply: stream its words, start a Nod job for each ask_pip call."""
        started = time.monotonic_ns()
        self._emit(ev.FRONT_REQUEST_STARTED)
        text, held, calls, first = "", "", [], False
        done = FrontDone()
        async for event in self.front.stream(self._messages, TOOLS):
            match event:
                case TextChunk():
                    if not first:
                        first = True
                        self._emit(ev.FRONT_FIRST_TOKEN, since_request_us=(time.monotonic_ns() - started) // 1000)
                    text += event.text
                    held += event.text
                    # Hold back what could still become "SKIP"; release it once it can't.
                    if not SKIP.startswith(text.strip().upper()):
                        yield TextDelta(text=held, source="stream")
                        held = ""
                case ToolCall():
                    if not first:
                        first = True
                        self._emit(ev.FRONT_FIRST_TOKEN, since_request_us=(time.monotonic_ns() - started) // 1000)
                    calls.append(event)
                case FrontDone():
                    done = event
        assistant: dict = {"role": "assistant", "content": text or None}
        if calls:
            assistant["tool_calls"] = [{"id": c.call_id, "type": "function",
                                        "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                                       for c in calls]
        self._messages.append(assistant)
        for call in calls:
            request = str(call.arguments.get("request") or "").strip()
            if call.name == "ask_pip" and request:
                self._start_job(request)
                result = "Started. The answer will arrive later as a [Result] message."
            else:
                result = "Unknown tool or empty request; nothing was done."
            self._messages.append({"role": "tool", "tool_call_id": call.call_id, "content": result})
            yield call
        self._emit(ev.FRONT_COMPLETED, handoffs=len(calls), char_count=len(text), cost_usd=done.cost_usd,
                   served_by=done.served_by, total_us=(time.monotonic_ns() - started) // 1000)

    async def _retell(self, request: str, result: str) -> str:
        async with self._lock:
            self._messages.append({"role": "user", "content": result_message(request, result)})
            spoken = ""
            try:
                async for event in self._generate():
                    if isinstance(event, TextDelta):
                        spoken += event.text
            except FrontModelError as exc:
                self._emit(ev.ERROR_OCCURRED, component="front", error_type="front_model_retell",
                           detail=str(exc)[:300], retryable=True)
                return result  # say Nod's words as written
            spoken = spoken.strip()
            return "" if spoken.upper().startswith(SKIP) else spoken

    # Nod jobs

    def _start_job(self, request: str, *, verbatim: bool = False) -> None:
        self._handoffs += 1
        job_id = new_id()
        self._jobs[job_id] = _Job(request=request, started_ns=time.monotonic_ns())
        self._emit(ev.HANDOFF_STARTED, job_id=job_id, char_count=len(request))
        self._spawn(self._run_job(job_id, verbatim))
        self._spawn(self._remind(job_id))

    async def _run_job(self, job_id: str, verbatim: bool) -> None:
        job = self._jobs[job_id]
        answer, outcome = "", "completed"
        try:
            async for event in self.nod.respond(self._nod_session or "", UserMessage(job.request, new_request_id())):
                match event:
                    case Submitted():
                        job.nod_message_id = event.assistant_message_id
                        if event.assistant_message_id:
                            self._nod_ids.add(event.assistant_message_id)
                    case TextDelta():
                        answer += event.text
                    case Blocked() | Deferred() | Failed():
                        outcome = type(event).__name__.lower()
                        answer = (answer + " " + event.spoken_notice).strip()
        except Exception as exc:  # the call must carry on whatever Nod does
            outcome = "error"
            answer = UNREACHABLE
            log.warning("handoff failed: %s", exc)
        finally:
            self._emit(ev.HANDOFF_COMPLETED, job_id=job_id, outcome=outcome, char_count=len(answer),
                       nod_us=(time.monotonic_ns() - job.started_ns) // 1000,
                       nod_message_id=job.nod_message_id)
        # An empty or "I'll check" answer leaves the request open for Nod's later reply.
        if answer.strip():
            await self._results.put((job_id, job.request, answer.strip(), verbatim))

    async def _remind(self, job_id: str) -> None:
        await asyncio.sleep(self.still_waiting_s)
        for _ in range(self.max_reminders):
            if job_id not in self._jobs or not self.pending_work:
                return
            # One reminder covers every open request.
            if time.monotonic_ns() - self._last_reminder_ns > self.still_waiting_s * 1e9:
                self._last_reminder_ns = time.monotonic_ns()
                await self._results.put((job_id, "", None, False))
            await asyncio.sleep(self.remind_every_s)

    async def _watch_nod_follow_ups(self) -> None:
        async for follow_up in self.nod.follow_ups(self._nod_ids):
            job_id, request = next(((i, j.request) for i, j in self._jobs.items()
                                    if j.nod_message_id == follow_up.reply_to_message_id), ("", "an earlier request"))
            self._emit(ev.NOD_FOLLOW_UP, nod_message_id=follow_up.assistant_message_id,
                       reply_to_message_id=follow_up.reply_to_message_id, char_count=len(follow_up.text))
            await self._results.put((job_id, request, follow_up.text, False))

    # Call summary

    async def call_summary(self) -> str | None:
        """A short summary of the parts of the call Nod has not seen, or None if there are none."""
        if self._front_only_turns == 0:
            return None
        async with self._lock:
            messages = [*self._messages, {"role": "user", "content": (
                "[The call has ended. Write a summary of anything said on this call that was not "
                "passed on through ask_pip, in two or three plain sentences for Toby's chat history. Leave out greetings, "
                "small talk and anything already handed off. If nothing is worth keeping, reply with exactly SKIP.]")}]
            text = ""
            async for event in self.front.stream(messages, []):
                if isinstance(event, TextChunk):
                    text += event.text
        text = text.strip()
        return None if not text or text.upper().startswith(SKIP) else text

    # Helpers

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _emit(self, event_type: str, **attrs) -> None:
        self.telemetry.emit(event_type, session_id=self.session_id, configuration_id=self.configuration_id, **attrs)
