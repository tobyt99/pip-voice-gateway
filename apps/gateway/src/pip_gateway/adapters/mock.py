"""Deterministic stand-in for Nod, for tests and the first browser slice."""

import asyncio
from collections.abc import AsyncIterator, Mapping, Set as AbstractSet
from dataclasses import dataclass, field

from pip_gateway.adapters.base import (
    AdapterCapabilities,
    Blocked,
    Completed,
    Failed,
    FollowUp,
    ReplyEvent,
    Running,
    Submitted,
    TextDelta,
    UserMessage,
)
from pip_gateway.ids import new_id

APPROVAL_NOTICE = "There's an approval waiting in Telegram or the Nod app. Deal with that and I'll carry on."


@dataclass
class MockAdapter:
    """Replies with canned text.

    `replies` maps a lower-cased, punctuation-free utterance to a reply. Anything
    else gets `default_reply`, where `{heard}` is replaced by the utterance.
    """

    replies: Mapping[str, str] = field(default_factory=dict)
    default_reply: str = "I heard you say: {heard}. This is the test assistant, not Pip."
    streaming: bool = True
    queue_delay_s: float = 0.0
    first_token_delay_s: float = 0.0
    chunk_delay_s: float = 0.0
    approval_pending: bool = False
    fail_with: str | None = None
    follow_up_reply: str | None = None  # spoken as a later background answer to every message
    follow_up_delay_s: float = 0.0

    name: str = "mock"
    version: str = "1"
    capabilities: AdapterCapabilities = field(
        default_factory=lambda: AdapterCapabilities(streaming=True, cancellation=False, progress_events=False)
    )
    sent: list[UserMessage] = field(default_factory=list)

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def create_session(self, user_id: str) -> str:
        return f"mock-thread-{user_id}"

    async def cancel(self, request_id: str) -> bool:
        return False

    async def follow_ups(self, message_ids: AbstractSet[str]) -> AsyncIterator[FollowUp]:
        if self.follow_up_reply is None:
            await asyncio.Event().wait()  # never
        done: set[str] = set()
        while True:
            for message_id in list(message_ids - done):
                done.add(message_id)
                await asyncio.sleep(self.follow_up_delay_s)
                yield FollowUp(text=self.follow_up_reply, reply_to_message_id=message_id,
                               assistant_message_id=new_id())
            await asyncio.sleep(0.01)

    def reply_for(self, text: str) -> str:
        key = "".join(c for c in text.lower() if c.isalnum() or c.isspace()).strip()
        return self.replies.get(key, self.default_reply.format(heard=text.strip()))

    async def respond(self, session_id: str, message: UserMessage) -> AsyncIterator[ReplyEvent]:
        if self.approval_pending:
            yield Blocked(reason="approval_pending", spoken_notice=APPROVAL_NOTICE)
            return
        if self.fail_with:
            yield Failed(code=self.fail_with, detail="mock failure", retryable=False,
                         spoken_notice="Sorry, I couldn't reach Pip.")
            return

        self.sent.append(message)
        yield Submitted(assistant_turn_id=new_id(), assistant_message_id=message.request_id)
        await asyncio.sleep(self.queue_delay_s)
        yield Running()
        await asyncio.sleep(self.first_token_delay_s)

        reply = self.reply_for(message.text)
        pieces = _split_words(reply) if self.streaming else [reply]
        for piece in pieces:
            yield TextDelta(text=piece, source="stream" if self.streaming else "final")
            await asyncio.sleep(self.chunk_delay_s)
        yield Completed(streamed=self.streaming, delta_count=len(pieces) if self.streaming else 0,
                        tool_steps=0, char_count=len(reply))


def _split_words(text: str, per_chunk: int = 3) -> list[str]:
    words = text.split(" ")
    chunks = [" ".join(words[i:i + per_chunk]) for i in range(0, len(words), per_chunk)]
    # Keep the separating spaces so the chunks join back to the original text.
    return [c + " " for c in chunks[:-1]] + chunks[-1:]
