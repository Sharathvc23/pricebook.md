"""Supersession of one pricebook by another (SPEC.md §10).

A seller replaces a pricebook by publishing one with a higher serial. A consumer that remembers
the last pricebook it accepted from an origin uses this check to refuse a rollback to an older
one, and to notice a seller publishing two different pricebooks under one serial.
"""

from __future__ import annotations

from typing import Any

from .canonical import digest
from .errors import PricebookError
from .schema import validate_pricebook


def check_succession(known: dict[str, Any] | None, candidate: dict[str, Any]) -> str:
    """Compare a verified ``candidate`` body with the last accepted one from the same origin.

    ``known`` is ``{"serial": int, "digest": "sha256:..."}`` or ``None`` on first contact.
    Returns ``"first"``, ``"unchanged"`` or ``"advanced"``. Raises :class:`PricebookError` with
    ``serial_rollback``, ``serial_conflict`` or ``previous_mismatch`` otherwise.
    """
    validate_pricebook(candidate)
    if known is None:
        return "first"
    serial = candidate["serial"]
    if serial < known["serial"]:
        raise PricebookError("serial_rollback")
    if serial == known["serial"]:
        if digest(candidate) != known["digest"]:
            raise PricebookError("serial_conflict")
        return "unchanged"
    if serial == known["serial"] + 1 and candidate["previous"] != known["digest"]:
        raise PricebookError("previous_mismatch")
    return "advanced"
