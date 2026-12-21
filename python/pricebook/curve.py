"""Checks on Ed25519 public keys that signature libraries do not agree on (SPEC.md §5.3).

Signature verification itself is left to a vetted library. What libraries differ on is which
public keys they will take: some accept an encoding that is not canonical, and most accept a
key of small order, for which one fixed signature verifies every message. A pricebook format
that anyone can check has to give the same answer everywhere, so these keys are refused here,
before any library sees them.

Plain affine arithmetic on integers. Nothing here handles a secret, so nothing here needs to
run in constant time.
"""

from __future__ import annotations

P = 2**255 - 19
ORDER = 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, -1, P) % P
_SQRT_MINUS_ONE = pow(2, (P - 1) // 4, P)

Point = tuple[int, int]
IDENTITY: Point = (0, 1)


def decode(data: bytes) -> Point | None:
    """Decode a 32-byte point as RFC 8032 section 5.1.3 does, or return ``None``.

    Refused: a y coordinate that is not below the field prime, a y with no matching x, and
    the encoding of x = 0 with the sign bit set.
    """
    if len(data) != 32:
        return None
    y = int.from_bytes(data, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    if y >= P:
        return None
    u = (y * y - 1) % P
    v = (D * y * y + 1) % P
    x = u * pow(v, 3, P) * pow(u * pow(v, 7, P), (P - 5) // 8, P) % P
    if (v * x * x - u) % P != 0:
        if (v * x * x + u) % P != 0:
            return None
        x = x * _SQRT_MINUS_ONE % P
    if x == 0 and sign:
        return None
    if x & 1 != sign:
        x = P - x
    return (x, y)


def encode(point: Point) -> bytes:
    x, y = point
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def add(a: Point, b: Point) -> Point:
    x1, y1 = a
    x2, y2 = b
    t = D * x1 * x2 * y1 * y2 % P
    return ((x1 * y2 + x2 * y1) * pow(1 + t, -1, P) % P, (y1 * y2 + x1 * x2) * pow(1 - t, -1, P) % P)


def multiply(scalar: int, point: Point) -> Point:
    result = IDENTITY
    while scalar > 0:
        if scalar & 1:
            result = add(result, point)
        point = add(point, point)
        scalar >>= 1
    return result


def has_small_order(point: Point) -> bool:
    """True for the eight points whose order divides 8."""
    return multiply(8, point) == IDENTITY


def usable_public_key(data: bytes) -> bool:
    """True when ``data`` is the canonical encoding of a point that is not of small order."""
    point = decode(data)
    return point is not None and not has_small_order(point)
