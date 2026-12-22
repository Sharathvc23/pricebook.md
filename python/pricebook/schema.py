"""Structural validation of pricebook bodies, signed files and quote requests (SPEC.md §4, §7).

Every rule here is mirrored one for one in the JavaScript implementation and exercised by the
conformance vectors. Validation fails closed: unknown members are refused, not ignored.
"""

from __future__ import annotations

import calendar
import re
from datetime import datetime, timezone
from typing import Any

from .canonical import MAX_SAFE_INTEGER
from .errors import PricebookError

SPEC = "pricebook.md/0.2"

_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_AMOUNT = re.compile(r"0|[1-9][0-9]{0,29}")
_QUANTITY = re.compile(r"0|[1-9][0-9]{0,17}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_TIME = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z")
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ORIGIN = re.compile(rf"https://({_LABEL}(?:\.{_LABEL})*)(?::([1-9][0-9]{{0,4}}))?")
_ASSET_CODE = re.compile(r"[A-Z0-9]{2,12}")
_UNIT = re.compile(r"[a-z0-9_]{1,32}")
_PERIOD = re.compile(r"P[1-9][0-9]{0,3}[DWMY]")
_NONCE = re.compile(r"[A-Za-z0-9_-]{22,86}")
_KEY_ID = re.compile(r"[A-Za-z0-9_-]{43}")
_ALG = re.compile(r"[A-Za-z0-9-]{1,32}")
_SIG = re.compile(r"[A-Za-z0-9_-]{1,131072}")
_BOOK = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")

MODELS = ("fixed", "per_unit", "graduated", "volume")
MAX_ITEMS = 1024
MAX_BANDS = 64
MAX_ENTITLEMENTS = 64
MAX_LINES = 256
MAX_SIGNATURES = 8
MAX_TTL_SECONDS = 2_592_000
MAX_PROFILES = 8
PROFILES = ("usage",)
DEFAULT_BOOK = "default"


class _Fail(Exception):
    pass


def _fail(detail: str) -> None:
    raise _Fail(detail)


def _obj(value: Any, where: str, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(f"{where}: not an object")
    for key in value:
        if key not in required and key not in optional:
            _fail(f"{where}: unknown member {key!r}")
    for key in required:
        if key not in value:
            _fail(f"{where}: missing member {key!r}")
    return value


def _match(value: Any, pattern: re.Pattern[str], where: str) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        _fail(f"{where}: bad value")
    return value


def _text(value: Any, where: str, limit: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= limit:
        _fail(f"{where}: bad text")
    return value


def _int(value: Any, where: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        _fail(f"{where}: bad integer")
    return value


def _list(value: Any, where: str, low: int, high: int) -> list[Any]:
    if not isinstance(value, list) or not low <= len(value) <= high:
        _fail(f"{where}: bad array")
    return value


def parse_time(value: Any) -> int:
    """Seconds since the Unix epoch for a ``YYYY-MM-DDTHH:MM:SSZ`` timestamp, or raise."""
    match = _TIME.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise _Fail("bad timestamp")
    year, month, day, hour, minute, second = (int(part) for part in match.groups())
    if not 2000 <= year <= 9998:
        raise _Fail("timestamp year out of range")
    try:
        moment = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
    except ValueError:
        raise _Fail("bad timestamp") from None
    return calendar.timegm(moment.timetuple())


def format_time(epoch_seconds: int) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _origin(value: Any) -> None:
    """``https://`` host, then a port only when it is not 443. Lower case, no path."""
    match = _ORIGIN.fullmatch(value) if isinstance(value, str) else None
    if match is None or len(match.group(1)) > 253:
        _fail("seller.origin: bad value")
    port = match.group(2)
    if port is not None and (port == "443" or int(port) > 65535):
        _fail("seller.origin: bad port")


def _item(item: Any, where: str) -> str:
    if not isinstance(item, dict):
        _fail(f"{where}: not an object")
    model = item.get("model")
    if model not in MODELS:
        _fail(f"{where}: unknown model")
    common = ("description", "unit")
    metered = ("minimum_quantity", "minimum_charge", "maximum_charge")
    if model == "fixed":
        _obj(item, where, ("id", "model", "amount"), (*common, "period"))
        _match(item["amount"], _AMOUNT, f"{where}.amount")
        if "period" in item:
            _match(item["period"], _PERIOD, f"{where}.period")
    elif model == "per_unit":
        _obj(item, where, ("id", "model", "per", "amount"), (*common, *metered))
        _match(item["amount"], _AMOUNT, f"{where}.amount")
    else:
        _obj(item, where, ("id", "model", "per", "bands"), (*common, *metered))
        previous = 0
        bands = _list(item["bands"], f"{where}.bands", 1, MAX_BANDS)
        for index, band in enumerate(bands):
            _obj(band, f"{where}.bands[{index}]", ("up_to", "amount"))
            _match(band["amount"], _AMOUNT, f"{where}.bands[{index}].amount")
            if band["up_to"] is None:
                if index != len(bands) - 1:
                    _fail(f"{where}.bands[{index}]: open band is not last")
            else:
                up_to = int(_match(band["up_to"], _QUANTITY, f"{where}.bands[{index}].up_to"))
                if up_to <= previous:
                    _fail(f"{where}.bands[{index}]: up_to does not increase")
                previous = up_to
    _match(item["id"], _ID, f"{where}.id")
    if "description" in item:
        _text(item["description"], f"{where}.description", 500)
    if "unit" in item:
        _match(item["unit"], _UNIT, f"{where}.unit")
    if model != "fixed":
        if int(_match(item["per"], _QUANTITY, f"{where}.per")) < 1:
            _fail(f"{where}.per: zero")
        if "minimum_quantity" in item:
            _match(item["minimum_quantity"], _QUANTITY, f"{where}.minimum_quantity")
        for key in ("minimum_charge", "maximum_charge"):
            if key in item:
                _match(item[key], _AMOUNT, f"{where}.{key}")
        if "minimum_charge" in item and "maximum_charge" in item:
            if int(item["minimum_charge"]) > int(item["maximum_charge"]):
                _fail(f"{where}: minimum_charge exceeds maximum_charge")
    return item["id"]


def _body(body: Any) -> None:
    _obj(
        body,
        "pricebook",
        ("spec", "seller", "serial", "valid_from", "valid_until", "quote_ttl_seconds", "asset", "items"),
        ("previous", "entitlements", "extensions", "book", "profiles"),
    )
    if body["spec"] != SPEC:
        _fail("spec: not the version string")
    seller = _obj(body["seller"], "seller", ("origin",), ("name",))
    _origin(seller["origin"])
    if "name" in seller:
        _text(seller["name"], "seller.name", 200)
    serial = _int(body["serial"], "serial", 1, MAX_SAFE_INTEGER)
    if serial == 1:
        if "previous" in body:
            _fail("previous: present on serial 1")
    else:
        if "previous" not in body:
            _fail("previous: missing on serial above 1")
        _match(body["previous"], _DIGEST, "previous")
    if parse_time(body["valid_from"]) >= parse_time(body["valid_until"]):
        _fail("valid_from is not before valid_until")
    _int(body["quote_ttl_seconds"], "quote_ttl_seconds", 1, MAX_TTL_SECONDS)
    asset = _obj(body["asset"], "asset", ("code", "scale"), ("ref",))
    _match(asset["code"], _ASSET_CODE, "asset.code")
    _int(asset["scale"], "asset.scale", 0, 30)
    if "ref" in asset:
        _text(asset["ref"], "asset.ref", 200)
    item_ids: set[str] = set()
    for index, item in enumerate(_list(body["items"], "items", 1, MAX_ITEMS)):
        item_id = _item(item, f"items[{index}]")
        if item_id in item_ids:
            _fail(f"items[{index}]: duplicate id")
        item_ids.add(item_id)
    entitlement_ids: set[str] = set()
    for index, entitlement in enumerate(_list(body.get("entitlements", []), "entitlements", 0, MAX_ENTITLEMENTS)):
        where = f"entitlements[{index}]"
        _obj(entitlement, where, ("id", "discount_bps", "items"), ("proof", "description"))
        entitlement_id = _match(entitlement["id"], _ID, f"{where}.id")
        if entitlement_id in entitlement_ids:
            _fail(f"{where}: duplicate id")
        entitlement_ids.add(entitlement_id)
        _int(entitlement["discount_bps"], f"{where}.discount_bps", 1, 10000)
        covered: set[str] = set()
        for item_id in _list(entitlement["items"], f"{where}.items", 1, MAX_ITEMS):
            if not isinstance(item_id, str) or item_id not in item_ids or item_id in covered:
                _fail(f"{where}.items: unknown or repeated item")
            covered.add(item_id)
        if "proof" in entitlement:
            _match(entitlement["proof"], _ID, f"{where}.proof")
        if "description" in entitlement:
            _text(entitlement["description"], f"{where}.description", 500)
    if "extensions" in body and not isinstance(body["extensions"], dict):
        _fail("extensions: not an object")
    if "book" in body:
        if _match(body["book"], _BOOK, "book") == DEFAULT_BOOK:
            _fail("book: the default book is written by leaving book out")
    if "profiles" in body:
        named: set[str] = set()
        for profile in _list(body["profiles"], "profiles", 1, MAX_PROFILES):
            if profile not in PROFILES or profile in named:
                _fail("profiles: unknown or repeated profile")
            named.add(profile)


def book_of(body: dict[str, Any]) -> str:
    """The book a valid body belongs to (SPEC.md 4.8): its ``book``, or ``default``."""
    book = body.get("book", DEFAULT_BOOK)
    assert isinstance(book, str)
    return book


def has_profile(body: dict[str, Any], profile: str) -> bool:
    """Whether a valid body uses ``profile`` (SPEC.md 4.9)."""
    return profile in body.get("profiles", [])


def is_book_name(value: Any) -> bool:
    """Whether ``value`` names a book: ``default``, or a ``book`` a body may carry (SPEC.md 4.8)."""
    return isinstance(value, str) and _BOOK.fullmatch(value) is not None


def validate_pricebook(body: Any) -> None:
    """Raise ``unsupported_spec`` or ``schema_invalid`` unless ``body`` is a valid pricebook of this version."""
    if isinstance(body, dict) and isinstance(body.get("spec"), str) and body["spec"] != SPEC:
        raise PricebookError("unsupported_spec", body["spec"][:64])
    try:
        _body(body)
    except _Fail as exc:
        raise PricebookError("schema_invalid", str(exc)) from None


def validate_file(document: Any) -> None:
    """Validate a signed pricebook file: ``{"pricebook": body, "signatures": [...]}``."""
    try:
        _obj(document, "file", ("pricebook", "signatures"))
        for index, signature in enumerate(_list(document["signatures"], "signatures", 1, MAX_SIGNATURES)):
            where = f"signatures[{index}]"
            _obj(signature, where, ("alg", "key_id", "sig"))
            _match(signature["alg"], _ALG, f"{where}.alg")
            _match(signature["key_id"], _KEY_ID, f"{where}.key_id")
            _match(signature["sig"], _SIG, f"{where}.sig")
    except _Fail as exc:
        raise PricebookError("schema_invalid", str(exc)) from None
    validate_pricebook(document["pricebook"])


def validate_request(request: Any) -> None:
    """Raise ``request_invalid`` unless ``request`` is a valid quote request of this version."""
    try:
        _obj(
            request,
            "request",
            ("spec", "pricebook_digest", "asset", "evaluated_at", "nonce", "mode", "lines"),
            ("entitlements",),
        )
        if request["spec"] != SPEC:
            _fail("spec: unsupported")
        _match(request["pricebook_digest"], _DIGEST, "pricebook_digest")
        _match(request["asset"], _ASSET_CODE, "asset")
        parse_time(request["evaluated_at"])
        _match(request["nonce"], _NONCE, "nonce")
        if request["mode"] not in ("final", "cap"):
            _fail("mode: unknown")
        for index, line in enumerate(_list(request["lines"], "lines", 1, MAX_LINES)):
            where = f"lines[{index}]"
            _obj(line, where, ("item", "quantity"), ("prior_quantity",))
            _match(line["item"], _ID, f"{where}.item")
            _match(line["quantity"], _QUANTITY, f"{where}.quantity")
            if "prior_quantity" in line:
                _match(line["prior_quantity"], _QUANTITY, f"{where}.prior_quantity")
        for index, claim in enumerate(_list(request.get("entitlements", []), "entitlements", 0, MAX_ENTITLEMENTS)):
            where = f"entitlements[{index}]"
            _obj(claim, where, ("id", "proof_digest"))
            _match(claim["id"], _ID, f"{where}.id")
            _match(claim["proof_digest"], _DIGEST, f"{where}.proof_digest")
    except _Fail as exc:
        raise PricebookError("request_invalid", str(exc)) from None
