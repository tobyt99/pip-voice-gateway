"""Assistant adapter interface (spec 6.2, adapted to Nod as found in Phase 0).

Nod accepts a message and replies later, sometimes with streamed deltas and
sometimes all at once (ADR-001). `respond()` hides that: it yields
`TextDelta`s in speaking order and never repeats text, then exactly one
terminal event (`Completed`, `Blocked`, `Deferred` or `Failed`).
"""

from collections.abc import AsyncIterator, Set as AbstractSet
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class AdapterCapabilities:
    streaming: bool
    cancellation: bool
    progress_events: bool


@dataclass(frozen=True)
class UserMessage:
    text: str
    # UUID sent as Nod's clientMessageId. A retry must reuse it.
    request_id: str


@dataclass(frozen=True)
class Submitted:
    """The assistant accepted the message."""

    assistant_turn_id: str | None
    assistant_message_id: str | None


@dataclass(frozen=True)
class Running:
    """The assistant started working on the message (queue wait over)."""


@dataclass(frozen=True)
class Progress:
    kind: Literal["model", "tool", "other"]
    title: str


@dataclass(frozen=True)
class TextDelta:
    text: str
    # "stream": arrived while the reply was being written.
    # "final": recovered from the finished reply because it never streamed.
    source: Literal["stream", "final"]


@dataclass(frozen=True)
class Completed:
    streamed: bool
    delta_count: int
    tool_steps: int
    char_count: int


@dataclass(frozen=True)
class Blocked:
    """The message was not sent. The gateway speaks `spoken_notice` instead."""

    reason: Literal["approval_pending"]
    spoken_notice: str


@dataclass(frozen=True)
class Deferred:
    """The assistant is still working, but the call stops waiting for it.

    Not a failure: the reply still arrives in the chat. The gateway speaks
    `spoken_notice` and frees the call for the next turn.
    """

    waited_s: float
    spoken_notice: str


@dataclass(frozen=True)
class Failed:
    code: str
    detail: str
    # True only when resending the same request id is known to be safe.
    retryable: bool
    spoken_notice: str


@dataclass(frozen=True)
class FollowUp:
    """A later reply to a message sent on this call, outside its own turn.

    Pip answers calendar and email questions with "I'll check" and posts the
    answer from a background task about a minute later (observed 12 Dec 2026,
    docs/phase-1/latency-run.md).
    """

    text: str
    reply_to_message_id: str
    assistant_message_id: str


ReplyEvent = Submitted | Running | Progress | TextDelta | Completed | Blocked | Deferred | Failed
TERMINAL_EVENTS = (Completed, Blocked, Deferred, Failed)


class AssistantAdapter(Protocol):
    name: str
    version: str
    capabilities: AdapterCapabilities

    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    async def health_check(self) -> bool: ...

    async def create_session(self, user_id: str) -> str:
        """Return the assistant-side conversation id to use for this call."""
        ...

    def respond(self, session_id: str, message: UserMessage) -> AsyncIterator[ReplyEvent]: ...

    def follow_ups(self, message_ids: AbstractSet[str]) -> AsyncIterator[FollowUp]:
        """Yield later replies to any of `message_ids`, a set the caller keeps adding to."""
        ...

    async def cancel(self, request_id: str) -> bool:
        """Cancel one request. Returns False when that is not safely possible."""
        ...
