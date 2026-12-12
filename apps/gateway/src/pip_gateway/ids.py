"""Identifier helpers.

Gateway records use ULIDs (sortable by time). Nod's `clientMessageId` must be
a UUID, so request ids sent to Nod use UUIDv4.
"""

import uuid

from ulid import ULID


def new_id() -> str:
    return str(ULID())


def new_request_id() -> str:
    return str(uuid.uuid4())
