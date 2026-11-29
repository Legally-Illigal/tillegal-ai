"""Versioned typed canonical codec. Hashes bind content, never source authenticity."""

import json
import math
from datetime import UTC, date, datetime
from enum import Enum
from hashlib import sha256
from uuid import UUID

from .contracts import VerifyError

MAX_BYTES = 2500000
MAX_DEPTH = 64


def _tree(value, depth=0):
    if depth > MAX_DEPTH:
        raise VerifyError("VERIFY_DEPTH_LIMIT")

    def child(v):
        return _tree(v, depth + 1)

    if isinstance(value, Enum):
        return child(value.value)
    if value is None:
        return ["null"]
    if type(value) is bool:
        return ["bool", value]
    if type(value) is int:
        return ["int", str(value)]
    if type(value) is float:
        if not math.isfinite(value):
            raise VerifyError("VERIFY_NONFINITE_NUMBER")
        return ["float64", value.hex()]
    if isinstance(value, str):
        value.encode("utf-8", errors="strict")
        return ["str", value]
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise VerifyError("VERIFY_NAIVE_DATETIME")
        return ["datetime", value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")]
    if isinstance(value, date):
        return ["date", value.isoformat()]
    if isinstance(value, UUID):
        return ["uuid", str(value)]
    if type(value) in (list, tuple):
        return ["array", [child(v) for v in value]]
    if type(value) is dict and all(type(k) is str for k in value):
        return ["object", [[k, child(value[k])] for k in sorted(value)]]
    raise VerifyError("VERIFY_UNSUPPORTED_TYPE")


def canonical_bytes(value) -> bytes:
    try:
        return json.dumps(_tree(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (UnicodeError, ValueError, TypeError, RecursionError) as exc:
        if isinstance(exc, VerifyError):
            raise
        raise VerifyError("VERIFY_CANONICAL_ENCODING_ERROR") from None


def digest(value, kind: str) -> str:
    if kind not in {"summary", "carrier", "context"}:
        raise VerifyError("VERIFY_DIGEST_DOMAIN")
    return sha256(b"tillegal-verify-bind-v1\0" + kind.encode("ascii") + b"\0" + canonical_bytes(value)).hexdigest()


def strict_loads(raw: str | bytes, *, max_bytes: int = MAX_BYTES):
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise VerifyError("VERIFY_DUPLICATE_JSON_KEY")
            result[k] = v
        return result

    def constant(_):
        raise VerifyError("VERIFY_NONFINITE_NUMBER")

    try:
        data = raw.encode("utf-8", errors="strict") if isinstance(raw, str) else raw
        if not isinstance(data, bytes) or len(data) > max_bytes:
            raise VerifyError("VERIFY_INPUT_SIZE_LIMIT")
        result = json.loads(data.decode("utf-8", errors="strict"), object_pairs_hook=pairs, parse_constant=constant)
        canonical_bytes(result)
        return result
    except VerifyError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise VerifyError("VERIFY_INVALID_JSON") from None


def snapshot_bytes(value) -> bytes:
    canonical_bytes(value)
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise VerifyError("VERIFY_INVALID_SNAPSHOT") from None
    if len(raw) > MAX_BYTES:
        raise VerifyError("VERIFY_INPUT_SIZE_LIMIT")
    return raw
