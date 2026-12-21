"""Verification of a signed pricebook file (SPEC.md §5 and §6).

This stage is separate from evaluation on purpose. Fetching the file and the key set from the
seller's origin is the caller's job; everything here works on bytes already in hand.
"""

from __future__ import annotations

from typing import Any

from .canonical import canonicalize, digest, strict_parse
from .curve import decode as decode_point
from .curve import has_small_order
from .errors import PricebookError
from .keys import b64url_decode, b64url_encode, trusted_keys
from .schema import SPEC, validate_file

SIGNING_CONTEXT = (SPEC + "/pricebook\n").encode("ascii")


def signing_input(body: Any) -> bytes:
    """The bytes an Ed25519 signature covers: a fixed context line, then the canonical body."""
    return SIGNING_CONTEXT + canonicalize(body)


def _ed25519_verify(public_key: bytes, signature: bytes, message: bytes) -> bool:
    """SPEC.md section 5.2. The library checks S and the equation; R of small order is refused here."""
    if len(signature) != 64:
        return False
    commitment = decode_point(signature[:32])
    if commitment is None or has_small_order(commitment):
        return False
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise RuntimeError("signature verification needs the 'cryptography' package: pip install cryptography") from exc
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
    except (InvalidSignature, ValueError):
        return False
    return True


def sign_pricebook(body: Any, private_seed: bytes) -> bytes:
    """Return the canonical bytes of a signed pricebook file for ``body`` (publisher side)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from .keys import key_id
    from .schema import validate_pricebook

    validate_pricebook(body)
    key = Ed25519PrivateKey.from_private_bytes(private_seed)
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    signature = {"alg": "Ed25519", "key_id": key_id(b64url_encode(public)), "sig": b64url_encode(key.sign(signing_input(body)))}
    return canonicalize({"pricebook": body, "signatures": [signature]})


def verify_file(data: bytes, jwks: Any, pin: str | None = None, origin: str | None = None) -> dict[str, Any]:
    """Verify a signed pricebook file against a seller key set.

    ``jwks`` is the key set, either as the bytes that were fetched (read under the strict
    profile) or as an already parsed value. ``origin`` is the origin the key set was fetched from. Give it whenever the keys came from
    the network: a key set only speaks for the origin that served it. ``pin`` is the digest
    pinned by a PRICEBOOK.md, when one was read.

    Returns ``{"result": "verified", "pricebook_digest", "key_id", "pricebook"}`` or
    ``{"result": "failed", "reason"}``. Never raises for a bad file or key set.
    """
    try:
        document = strict_parse(data)
        if canonicalize(document) != data:
            raise PricebookError("non_canonical")
        validate_file(document)
        body = document["pricebook"]
        if origin is not None and body["seller"]["origin"] != origin:
            raise PricebookError("origin_mismatch")
        pricebook_digest = digest(body)
        if pin is not None and pin != pricebook_digest:
            raise PricebookError("digest_mismatch")
        if isinstance(jwks, (bytes, bytearray)):
            jwks = strict_parse(bytes(jwks))
        keys = trusted_keys(jwks)
        candidates = [s for s in document["signatures"] if s["alg"] == "Ed25519" and s["key_id"] in keys]
        if not candidates:
            raise PricebookError("no_trusted_signature")
        message = signing_input(body)
        for signature in candidates:
            try:
                raw = b64url_decode(signature["sig"])
            except ValueError:
                continue
            if b64url_encode(raw) == signature["sig"] and _ed25519_verify(keys[signature["key_id"]], raw, message):
                return {
                    "result": "verified",
                    "pricebook_digest": pricebook_digest,
                    "key_id": signature["key_id"],
                    "pricebook": body,
                }
        raise PricebookError("signature_invalid")
    except PricebookError as exc:
        return {"result": "failed", "reason": exc.reason}
