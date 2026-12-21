"""Seller key sets (SPEC.md §5.3): a JWK Set of Ed25519 keys, identified by RFC 7638 thumbprint."""

from __future__ import annotations

import base64
import hashlib
import re
from typing import Any

from .curve import usable_public_key
from .errors import PricebookError

_X = re.compile(r"[A-Za-z0-9_-]{43}")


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
    encoding of a curve point or when the point has small order.
    """
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        raise PricebookError("keys_invalid")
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
