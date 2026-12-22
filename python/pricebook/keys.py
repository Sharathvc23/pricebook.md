"""Seller key sets (SPEC.md §5.3): a JWK Set of Ed25519 keys, identified by RFC 7638 thumbprint."""

from __future__ import annotations

import base64
import hashlib
import re
from typing import Any

from .canonical import MAX_SAFE_INTEGER
from .curve import usable_public_key
from .errors import PricebookError

_X = re.compile(r"[A-Za-z0-9_-]{43}")
_BOOK = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
MAX_MIN_SERIALS = 64


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    if re.fullmatch(r"[A-Za-z0-9_-]*", text) is None or len(text) % 4 == 1:
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def key_id(x: str) -> str:
    """RFC 7638 thumbprint of an Ed25519 public JWK whose ``x`` member is ``x``."""
    canonical = '{"crv":"Ed25519","kty":"OKP","x":"' + x + '"}'
    return b64url_encode(hashlib.sha256(canonical.encode("ascii")).digest())


def trusted_keys(jwks: Any) -> dict[str, bytes]:
    """Map key id to raw public key for every Ed25519 key in a JWK Set. Other keys are ignored.

    An Ed25519 key is refused, and the whole set with it, when its ``x`` is not the canonical
    encoding of a curve point or when the point has small order. So is a malformed
    ``min_serial`` (SPEC.md 5.3); read it with :func:`min_serials`.
    """
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        raise PricebookError("keys_invalid")
    min_serials(jwks)
    out: dict[str, bytes] = {}
    for jwk in jwks["keys"]:
        if not isinstance(jwk, dict):
            raise PricebookError("keys_invalid")
        if jwk.get("kty") != "OKP" or jwk.get("crv") != "Ed25519":
            continue
        x = jwk.get("x")
        if not isinstance(x, str) or _X.fullmatch(x) is None:
            raise PricebookError("keys_invalid")
        raw = b64url_decode(x)
        if b64url_encode(raw) != x or not usable_public_key(raw):
            raise PricebookError("keys_invalid")
        out[key_id(x)] = raw
    return out


def min_serials(jwks: Any) -> dict[str, int]:
    """The key set's ``min_serial`` (SPEC.md 5.3): book name to the lowest serial still in force.

    A set without one gives ``{}``. A malformed one raises ``keys_invalid``.
    """
    if not isinstance(jwks, dict):
        raise PricebookError("keys_invalid")
    if "min_serial" not in jwks:
        return {}
    value = jwks["min_serial"]
    if not isinstance(value, dict) or len(value) > MAX_MIN_SERIALS:
        raise PricebookError("keys_invalid")
    out: dict[str, int] = {}
    for book, serial in value.items():
        if _BOOK.fullmatch(book) is None:
            raise PricebookError("keys_invalid")
        if isinstance(serial, bool) or not isinstance(serial, int) or not 1 <= serial <= MAX_SAFE_INTEGER:
            raise PricebookError("keys_invalid")
        out[book] = serial
    return out
