"""Opaque cursors for keyset pagination (ADR-016): stable under concurrent inserts."""

import base64
import binascii
import datetime as dt
import json
import uuid

from app.services.errors import InvalidCursorError


def _encode(payload: dict[str, str | int]) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(cursor: str) -> dict[str, str | int]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        payload = json.loads(raw)
    except (binascii.Error, ValueError) as exc:
        raise InvalidCursorError("malformed cursor") from exc
    if not isinstance(payload, dict):
        raise InvalidCursorError("malformed cursor")
    return payload


def encode_time_cursor(created_at: dt.datetime, row_id: uuid.UUID) -> str:
    return _encode({"t": created_at.isoformat(), "i": str(row_id)})


def decode_time_cursor(cursor: str) -> tuple[dt.datetime, uuid.UUID]:
    payload = _decode(cursor)
    try:
        return dt.datetime.fromisoformat(str(payload["t"])), uuid.UUID(str(payload["i"]))
    except (KeyError, ValueError) as exc:
        raise InvalidCursorError("malformed cursor") from exc


def encode_seq_cursor(seq: int) -> str:
    return _encode({"s": seq})


def decode_seq_cursor(cursor: str) -> int:
    payload = _decode(cursor)
    seq = payload.get("s")
    if not isinstance(seq, int) or seq < 0:
        raise InvalidCursorError("malformed cursor")
    return seq
