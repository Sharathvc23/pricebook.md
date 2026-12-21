"""Strict JSON profile and canonical serialization (SPEC.md §3).

The profile is a subset of JSON on which RFC 8785 (JCS) canonicalization has no hard cases:
numbers are integers within the IEEE-754 safe range, object keys are ASCII and unique, strings
are well-formed Unicode. Money never appears as a JSON number; it is carried as digit strings.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .errors import PricebookError

MAX_BYTES = 1_048_576
# A receipt can be larger than its pricebook; this is its limit (SPEC.md section 9.4).
MAX_RECEIPT_BYTES = 2_097_152
MAX_DEPTH = 32
MAX_SAFE_INTEGER = 2**53 - 1

_ESCAPES = {0x08: "\\b", 0x09: "\\t", 0x0A: "\\n", 0x0C: "\\f", 0x0D: "\\r", 0x22: '\\"', 0x5C: "\\\\"}


def _parse_int(token: str) -> int:
    digits = token[1:] if token.startswith("-") else token
    if len(digits) > 16 or abs(int(token)) > MAX_SAFE_INTEGER:
        raise PricebookError("integer_out_of_range", token[:32])
    return int(token)


def _parse_float(token: str) -> Any:
    raise PricebookError("non_integer_number", token[:32])


def _parse_constant(token: str) -> Any:
    raise PricebookError("malformed_json", token)


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if any(0xD800 <= ord(char) <= 0xDFFF for char in key):
            raise PricebookError("invalid_string")
        if not key.isascii():
            raise PricebookError("non_ascii_key", key[:32])
        if key in out:
            raise PricebookError("duplicate_key", key[:32])
        out[key] = value
    return out


def _check(value: Any, depth: int) -> None:
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise PricebookError("invalid_string") from None
    elif isinstance(value, dict):
        if depth >= MAX_DEPTH:
            raise PricebookError("too_deep")
        for key, child in value.items():
            _check(key, depth + 1)
            _check(child, depth + 1)
    elif isinstance(value, list):
        if depth >= MAX_DEPTH:
            raise PricebookError("too_deep")
        for child in value:
            _check(child, depth + 1)


def strict_parse(data: bytes, *, max_bytes: int = MAX_BYTES) -> Any:
    """Parse ``data`` under the strict profile. Raises :class:`PricebookError` otherwise.

    ``max_bytes`` is 1 MiB for every document except a receipt, which is read with
    ``MAX_RECEIPT_BYTES`` (SPEC.md section 9.4).
    """
    if len(data) > max_bytes:
        raise PricebookError("too_large")
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise PricebookError("invalid_utf8") from None
    try:
        value = json.loads(
            text,
            parse_int=_parse_int,
            parse_float=_parse_float,
            parse_constant=_parse_constant,
            object_pairs_hook=_object,
        )
    except PricebookError:
        raise
    except RecursionError:
        raise PricebookError("too_deep") from None
    except ValueError as exc:
        raise PricebookError("malformed_json", str(exc)[:80]) from None
    _check(value, 0)
    return value


def _quote(text: str, out: list[str]) -> None:
    out.append('"')
    for char in text:
        code = ord(char)
        if code in _ESCAPES:
            out.append(_ESCAPES[code])
        elif code < 0x20:
            out.append(f"\\u{code:04x}")
        elif 0xD800 <= code <= 0xDFFF:
            raise PricebookError("invalid_string")
        else:
            out.append(char)
    out.append('"')


def _emit(value: Any, out: list[str], depth: int) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise PricebookError("integer_out_of_range")
        out.append(str(value))
    elif isinstance(value, str):
        _quote(value, out)
    elif isinstance(value, list):
        if depth >= MAX_DEPTH:
            raise PricebookError("too_deep")
        out.append("[")
        for index, child in enumerate(value):
            if index:
                out.append(",")
            _emit(child, out, depth + 1)
        out.append("]")
    elif isinstance(value, dict):
        if depth >= MAX_DEPTH:
            raise PricebookError("too_deep")
        if not all(isinstance(key, str) for key in value):
            raise PricebookError("malformed_json", "object key is not a string")
        out.append("{")
        for index, key in enumerate(sorted(value)):
            if not key.isascii():
                raise PricebookError("non_ascii_key", key[:32])
            if index:
                out.append(",")
            _quote(key, out)
            out.append(":")
            _emit(value[key], out, depth + 1)
        out.append("}")
    else:
        raise PricebookError("non_integer_number", type(value).__name__)


def canonicalize(value: Any) -> bytes:
    """Return the canonical bytes of ``value`` (RFC 8785 restricted to the strict profile)."""
    out: list[str] = []
    _emit(value, out, 0)
    return "".join(out).encode("utf-8")


def digest(value: Any) -> str:
    """``sha256:<hex>`` over the canonical bytes of ``value``."""
    return "sha256:" + hashlib.sha256(canonicalize(value)).hexdigest()
