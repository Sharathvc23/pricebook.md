"""``pricebook.toml``: a way to write a pricebook by hand. A convenience, not part of the standard.

The standard's own form is exact and awkward to type: amounts are whole numbers of the asset's
smallest unit, and a price below one such unit is written as an amount per many units. This
module reads prices the way people write them (``"0.005"`` per call) and compiles them to that
form without ever passing through a binary float. What it produces is an ordinary pricebook
body; nothing downstream knows or cares that it started as TOML.

    seller = "https://seller.example"
    asset = "USD"
    scale = 2
    valid_for = "30d"
    quote_ttl = "15m"

    [[item]]
    id = "api.call"
    price = "0.005"        # becomes {"per": "10", "amount": "5"}: 5 cents per 10 calls
"""

from __future__ import annotations

import datetime as _dt
import difflib
import re
import tomllib
from typing import Any

from .canonical import MAX_SAFE_INTEGER, digest
from .errors import PricebookError, ToolError
from .schema import SPEC, format_time, parse_time, validate_pricebook

PLACEHOLDER_SELLER = "https://seller.example"

_DECIMAL = re.compile(r"(0|[1-9][0-9]*)(?:\.([0-9]+))?")
_DURATION = re.compile(r"([1-9][0-9]{0,8})([smhdw])")
_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_PERCENT = re.compile(r"(0|[1-9][0-9]{0,2})(?:\.([0-9]{1,2}))?%")

_TOP = ("seller", "name", "book", "usage", "asset", "scale", "asset_ref", "valid_from", "valid_until", "valid_for", "quote_ttl", "item", "entitlement", "extensions")
_PRICING = ("fee", "price", "graduated", "volume")
_ITEM = ("id", "description", "unit", "per", "period", "minimum_quantity", "minimum_charge", "maximum_charge", *_PRICING)
_BAND = ("up_to", "price")
_ENTITLEMENT = ("id", "discount", "discount_bps", "items", "proof", "description")


class SourceError(ToolError):
    """``pricebook.toml`` says something that cannot be turned into a pricebook."""


class _Float(str):
    """A TOML float, kept as the text that was written so that no digit is lost."""


def _unknown(table: dict[str, Any], allowed: tuple[str, ...], where: str) -> None:
    for key in table:
        if key not in allowed:
            close = difflib.get_close_matches(key, allowed, n=1)
            hint = f"did you mean `{close[0]}`?" if close else "allowed here: " + ", ".join(allowed)
            raise SourceError(f"{where}: `{key}` is not something a pricebook source has", hint)


def _decimal(value: Any, where: str) -> tuple[int, int]:
    """A written amount as ``(digits, places)``: the amount is ``digits / 10**places``."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise SourceError(f"{where}: an amount is a number such as \"0.005\"", "write it in quotes, digits and at most one point")
    text = str(value)
    match = _DECIMAL.fullmatch(text)
    if match is None:
        hint = "use plain digits and at most one point, for example \"0.005\""
        if isinstance(value, _Float):
            hint = "exponents, signs, underscores, inf and nan are not amounts; write plain digits, for example \"0.005\""
        raise SourceError(f"{where}: `{text}` is not an amount", hint)
    fraction = (match.group(2) or "").rstrip("0")
    return int(match.group(1) + fraction), len(fraction)


def _whole(value: Any, where: str, least: int = 0) -> int:
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]*", value):
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or isinstance(value, _Float) or value < least:
        raise SourceError(f"{where}: expected a whole number of at least {least}", "quantities are counted in whole units")
    if value >= 10**18:
        raise SourceError(f"{where}: quantities have at most 18 digits")
    return value


def _money(value: Any, scale: int, code: str, where: str) -> str:
    """An amount of money that must be exact in the asset's smallest unit."""
    digits, places = _decimal(value, where)
    if places > scale:
        raise SourceError(
            f"{where}: {value} {code} has {places} decimal places, and scale = {scale} allows {scale}",
            "a charge is a whole number of the smallest unit; round it, or raise `scale`",
        )
    return _amount(digits * 10 ** (scale - places), where)


def _amount(value: int, where: str) -> str:
    if value >= 10**30:
        raise SourceError(f"{where}: the amount needs more than 30 digits in the smallest unit")
    return str(value)


def _rate(prices: list[tuple[Any, str]], per: int, scale: int) -> tuple[str, list[str]]:
    """Turn written prices per ``per`` units into whole amounts per a common, possibly larger, ``per``.

    ``"0.005"`` at scale 2 is half a smallest unit per unit sold. It becomes 5 per 10. Every
    price in one tier table shares the multiplier, because a table has a single ``per``.
    """
    parsed = [_decimal(value, where) for value, where in prices]
    widen = max(0, *(places - scale for _, places in parsed))
    amounts = [_amount(digits * 10 ** (scale + widen - places), where) for (digits, places), (_, where) in zip(parsed, prices)]
    wider = per * 10**widen
    if wider >= 10**18:
        raise SourceError(
            f"{prices[0][1]}: this price is too fine for scale = {scale}",
            "`per` would need more than 18 digits; raise `scale` or quote the price per more units",
        )
    return str(wider), amounts


def _item(table: Any, index: int, scale: int, code: str) -> dict[str, Any]:
    where = f"item {index + 1}"
    if not isinstance(table, dict):
        raise SourceError(f"{where}: not a table", "write each item under its own [[item]] heading")
    if isinstance(table.get("id"), str):
        where = f"item `{table['id']}`"
    _unknown(table, _ITEM, where)
    if "id" not in table:
        raise SourceError(f"{where}: missing `id`", 'give each item an id such as "api.call"')
    chosen = [key for key in _PRICING if key in table]
    if len(chosen) != 1:
        raise SourceError(
            f"{where}: needs exactly one of fee, price, graduated or volume" + (f" (found {', '.join(chosen)})" if chosen else ""),
            "`fee` is charged once, `price` is per unit, `graduated` and `volume` are tier tables",
        )
    kind = chosen[0]
    out: dict[str, Any] = {"id": table["id"]}
    for key in ("description", "unit"):
        if key in table:
            out[key] = table[key]
    if kind == "fee":
        for key in ("per", "minimum_quantity", "minimum_charge", "maximum_charge"):
            if key in table:
                raise SourceError(f"{where}: `{key}` does not apply to a fee", "a fee is charged once; use `price` for something sold by the unit")
        out["model"] = "fixed"
        out["amount"] = _money(table["fee"], scale, code, f"{where}, fee")
        if "period" in table:
            out["period"] = table["period"]
        return out
    if "period" in table:
        raise SourceError(f"{where}: `period` applies only to a fee")
    per = _whole(table.get("per", 1), f"{where}, per", least=1)
    if kind == "price":
        out["model"] = "per_unit"
        out["per"], (out["amount"],) = _rate([(table["price"], f"{where}, price")], per, scale)
    else:
        bands = table[kind]
        if not isinstance(bands, list) or not bands:
            raise SourceError(f"{where}: `{kind}` is a list of bands", "for example [{ up_to = 1000, price = \"5.00\" }, { price = \"3.50\" }]")
        prices = []
        limits: list[str | None] = []
        for number, band in enumerate(bands, start=1):
            spot = f"{where}, band {number}"
            if not isinstance(band, dict):
                raise SourceError(f"{spot}: not a table")
            _unknown(band, _BAND, spot)
            if "price" not in band:
                raise SourceError(f"{spot}: missing `price`")
            prices.append((band["price"], f"{spot}, price"))
            limits.append(str(_whole(band["up_to"], f"{spot}, up_to", least=1)) if "up_to" in band else None)
        out["model"] = kind
        out["per"], amounts = _rate(prices, per, scale)
        out["bands"] = [{"up_to": limit, "amount": amount} for limit, amount in zip(limits, amounts)]
    if "minimum_quantity" in table:
        out["minimum_quantity"] = str(_whole(table["minimum_quantity"], f"{where}, minimum_quantity"))
    for key in ("minimum_charge", "maximum_charge"):
        if key in table:
            out[key] = _money(table[key], scale, code, f"{where}, {key}")
    return out


def _entitlement(table: Any, index: int) -> dict[str, Any]:
    where = f"entitlement {index + 1}"
    if not isinstance(table, dict):
        raise SourceError(f"{where}: not a table", "write each one under its own [[entitlement]] heading")
    if isinstance(table.get("id"), str):
        where = f"entitlement `{table['id']}`"
    _unknown(table, _ENTITLEMENT, where)
    for key in ("id", "items"):
        if key not in table:
            raise SourceError(f"{where}: missing `{key}`")
    if ("discount" in table) == ("discount_bps" in table):
        raise SourceError(f"{where}: needs exactly one of `discount` or `discount_bps`", 'for example discount = "15%"')
    if "discount" in table:
        match = _PERCENT.fullmatch(table["discount"]) if isinstance(table["discount"], str) else None
        if match is None:
            raise SourceError(f"{where}: `discount` is a percentage with at most two decimals", 'for example "15%" or "12.5%"')
        bps = int(match.group(1)) * 100 + int((match.group(2) or "").ljust(2, "0"))
    else:
        bps = table["discount_bps"]
    out: dict[str, Any] = {"id": table["id"], "discount_bps": bps, "items": table["items"]}
    for key in ("proof", "description"):
        if key in table:
            out[key] = table[key]
    return out


def _moment(value: Any, where: str) -> int:
    """A point in time from a spec timestamp, a TOML date-time with an offset, or a TOML date."""
    if isinstance(value, _dt.datetime):
        if value.tzinfo is None:
            raise SourceError(f"{where}: the time has no zone", "end it with Z, for example 2027-01-04T00:00:00Z")
        if value.microsecond:
            raise SourceError(f"{where}: times are whole seconds")
        try:
            value = value.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except OverflowError:  # in UTC it falls before year 1 or after year 9999
            value = None
    elif isinstance(value, _dt.date):
        value = value.strftime("%Y-%m-%dT00:00:00Z")
    try:
        return parse_time(value)
    except Exception:
        raise SourceError(f"{where}: not a time this format accepts", "write YYYY-MM-DDTHH:MM:SSZ, for example 2027-01-04T00:00:00Z") from None


def parse_duration(value: Any, where: str) -> int:
    """Seconds in ``"90s"``, ``"15m"``, ``"12h"``, ``"30d"`` or ``"2w"``, or in a plain whole number."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    match = _DURATION.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise SourceError(f"{where}: not a length of time", 'write a number and a unit: "90s", "15m", "12h", "30d" or "2w"')
    return int(match.group(1)) * _SECONDS[match.group(2)]


def _plain(value: Any, where: str) -> Any:
    """The ``[extensions]`` table as JSON the strict profile allows."""
    if isinstance(value, _Float) or isinstance(value, (_dt.date, _dt.time)):
        raise SourceError(f"{where}: extensions hold strings, whole numbers, true or false, lists and tables", "write other values as strings")
    if isinstance(value, dict):
        for key in value:
            if not key.isascii():
                raise SourceError(f"{where}: the name `{key}` is not ASCII")
        return {key: _plain(item, f"{where}.{key}") for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item, f"{where}[{index}]") for index, item in enumerate(value)]
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > MAX_SAFE_INTEGER:
        raise SourceError(f"{where}: whole numbers stop at 2^53 - 1", "write larger numbers as strings")
    return value


def parse_source(text: str | bytes) -> dict[str, Any]:
    """Read ``pricebook.toml`` text. Numbers with a point are kept as written, never as floats."""
    if isinstance(text, (bytes, bytearray)):
        try:
            text = bytes(text).decode("utf-8")
        except UnicodeDecodeError:
            raise SourceError("the file is not UTF-8 text") from None
    try:
        return tomllib.loads(text, parse_float=_Float)
    except tomllib.TOMLDecodeError as exc:
        raise SourceError(f"not valid TOML: {exc}", "check quotes and brackets near that line") from None


def compile_source(source: dict[str, Any] | str | bytes, *, now: int, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compile a pricebook source into a pricebook body.

    ``now`` is the time of the build in seconds since the epoch. It is used only when the source
    gives no ``valid_from``. ``previous`` is the body this one replaces: the result gets the
    next serial and names it. Without it the result is serial 1.
    """
    if not isinstance(source, dict):
        source = parse_source(source)
    _unknown(source, _TOP, "pricebook.toml")
    for key in ("seller", "asset", "scale"):
        if key not in source:
            hints = {
                "seller": 'the https origin you publish from, for example seller = "https://seller.example"',
                "asset": 'what prices are in, for example asset = "USD"',
                "scale": "how many decimal places the asset's smallest unit has: 2 for cents, 6 for USDC",
            }
            raise SourceError(f"pricebook.toml: missing `{key}`", hints[key])
    scale, code = source["scale"], source["asset"]
    if isinstance(scale, bool) or not isinstance(scale, int) or isinstance(scale, _Float) or not 0 <= scale <= 30:
        raise SourceError("pricebook.toml: `scale` is a whole number from 0 to 30", "2 for cents, 6 for USDC, 0 for a unit with no fractions")
    if not isinstance(code, str):
        raise SourceError("pricebook.toml: `asset` is a code such as \"USD\"")

    if "valid_until" in source and "valid_for" in source:
        raise SourceError("pricebook.toml: give `valid_until` or `valid_for`, not both")
    if "valid_until" not in source and "valid_for" not in source:
        raise SourceError("pricebook.toml: missing `valid_for`", 'how long these prices stand, for example valid_for = "30d"')
    start = _moment(source["valid_from"], "valid_from") if "valid_from" in source else now
    if "valid_until" in source:
        end = _moment(source["valid_until"], "valid_until")
    else:
        end = start + parse_duration(source["valid_for"], "valid_for")
    if end <= start:
        raise SourceError("pricebook.toml: `valid_until` is not after `valid_from`")
    if "quote_ttl" not in source:
        raise SourceError("pricebook.toml: missing `quote_ttl`", 'how long a quote stays good, for example quote_ttl = "15m"')

    seller: dict[str, Any] = {"origin": source["seller"]}
    if "name" in source:
        seller["name"] = source["name"]
    asset: dict[str, Any] = {"code": code, "scale": scale}
    if "asset_ref" in source:
        asset["ref"] = source["asset_ref"]
    items = source.get("item", [])
    if not isinstance(items, list) or not items:
        raise SourceError("pricebook.toml: no items", "add at least one [[item]] section")
    body: dict[str, Any] = {
        "spec": SPEC,
        "seller": seller,
        "serial": 1,
        "valid_from": _stamp(start, "valid_from"),
        "valid_until": _stamp(end, "valid_until"),
        "quote_ttl_seconds": parse_duration(source["quote_ttl"], "quote_ttl"),
        "asset": asset,
        "items": [_item(table, index, scale, code) for index, table in enumerate(items)],
    }
    entitlements = source.get("entitlement", [])
    if not isinstance(entitlements, list):
        raise SourceError("pricebook.toml: write each entitlement under its own [[entitlement]] heading")
    if entitlements:
        body["entitlements"] = [_entitlement(table, index) for index, table in enumerate(entitlements)]
    if "book" in source:
        if not isinstance(source["book"], str) or source["book"] == "default" or re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", source["book"]) is None:
            raise SourceError(
                "pricebook.toml: `book` is a short lower-case name such as \"usdc\"",
                "letters, digits and hyphens, at most 32; leave `book` out for the origin's default book",
            )
        body["book"] = source["book"]
    if "usage" in source:
        if not isinstance(source["usage"], bool):
            raise SourceError("pricebook.toml: `usage` is true or false")
        if source["usage"]:
            body["profiles"] = ["usage"]
    if "extensions" in source:
        body["extensions"] = _plain(source["extensions"], "extensions")
    if previous is not None:
        if previous["seller"]["origin"] != seller["origin"]:
            raise SourceError(
                f"the pricebook being replaced belongs to {previous['seller']['origin']}, not {seller['origin']}",
                "a pricebook replaces an earlier one from the same seller only",
            )
        if previous.get("book", "default") != body.get("book", "default"):
            raise SourceError(
                f"the pricebook being replaced is book `{previous.get('book', 'default')}`, not `{body.get('book', 'default')}`",
                "each book has its own serials; replace a pricebook of the same book",
            )
        body["serial"] = previous["serial"] + 1
        body["previous"] = digest(previous)
    try:
        validate_pricebook(body)
    except PricebookError as exc:
        raise SourceError(f"the result is not a valid pricebook: {exc.detail or exc.reason}", _schema_hint(exc.detail)) from None
    return body


def _stamp(seconds: int, where: str) -> str:
    try:
        return format_time(seconds)
    except (ValueError, OverflowError, OSError):
        raise SourceError(f"{where}: the time is out of range") from None


def _schema_hint(detail: str) -> str:
    """What to change in the source for a refusal that the body validator reported."""
    for needle, hint in (
        ("seller.origin", "seller is https:// and a lower-case host name, with no path and no trailing slash"),
        ("asset.code", "asset is 2 to 12 capital letters or digits, such as USD or USDC"),
        ("quote_ttl_seconds", "quote_ttl is at least one second and at most 30 days"),
        ("up_to does not increase", "each band's up_to must be larger than the one before it"),
        ("open band is not last", "only the last band may leave out up_to"),
        ("duplicate id", "ids must be unique"),
        ("unknown or repeated item", "an entitlement's items must be ids of items in this file, each listed once"),
        ("minimum_charge exceeds", "minimum_charge must not be larger than maximum_charge"),
        ("discount_bps", "a discount is above 0% and at most 100%"),
        (".period", 'period is an ISO 8601 length such as "P1M", "P7D" or "P1Y"'),
        (".unit", "unit is lower-case letters, digits and underscores, such as call or gb_month"),
        (".id", "an id is lower-case letters, digits, dots, hyphens and underscores, at most 64 characters"),
        (".proof", "proof is a short lower-case label for the kind of evidence, such as vc"),
        ("timestamp", "times run from year 2000 to 9998"),
    ):
        if needle in detail:
            return hint
    return ""


def warnings(source: dict[str, Any], body: dict[str, Any], *, now: int) -> list[str]:
    """Things that are valid but probably not meant."""
    out = []
    if body["seller"]["origin"] == PLACEHOLDER_SELLER:
        out.append(f"seller is still the placeholder {PLACEHOLDER_SELLER}: set it to the https origin you will publish from")
    if parse_time(body["valid_until"]) <= now:
        out.append(f"these prices ended at {body['valid_until']}: every quote will be refused as expired")
    for item in body["items"]:
        if item["model"] in ("graduated", "volume") and item["bands"][-1]["up_to"] is not None:
            top = int(item["bands"][-1]["up_to"])
            out.append(f"item `{item['id']}`: the last band stops at {top:,}, so a larger quantity is refused. Leave `up_to` off the last band to price everything above it")
    return out


TEMPLATE = '''\
# pricebook.toml: the prices you publish. `pricebook build` compiles and signs this file.
#
# Amounts are written the way you would say them. They are read digit by digit, never as
# binary floating point, so "0.005" is exactly five thousandths.

seller = "{seller}"        # the https origin you publish from
name = "{name}"

asset = "USD"              # what prices are in
scale = 2                  # decimal places of its smallest unit: 2 for cents, 6 for USDC

valid_for = "30d"          # how long these prices stand, counted from each build
quote_ttl = "15m"          # how long a quote made from them stays good

usage = true               # tiers count the buyer's usage this billing period, not one order;
                           # leave it out and every order starts from the first band
# book = "usdc"            # a second price list at the same origin, for example in another asset

# Something sold by the unit. A price finer than the smallest unit is fine:
# 0.005 USD per call is stored as 5 cents per 10 calls.
[[item]]
id = "api.call"
description = "One API call."
unit = "call"
price = "0.005"

# A tier table. `graduated` prices each unit by the band it falls in; `volume` prices every
# unit at the rate of the band the total reaches. Here prices are per 1,000 tokens.
[[item]]
id = "tokens"
description = "Tokens processed."
unit = "token"
per = 1000
graduated = [
  {{ up_to = 1000000, price = "0.50" }},
  {{ up_to = 10000000, price = "0.35" }},
  {{ price = "0.20" }},      # no up_to: everything above
]

# Something charged once per order.
[[item]]
id = "support.priority"
description = "Priority support for one month."
fee = "25.00"
period = "P1M"

# A discount for buyers who can prove something about themselves. The evaluator applies the
# largest discount a buyer has proved; checking the proof is up to you.
[[entitlement]]
id = "partner"
description = "Verified partners."
discount = "15%"
items = ["api.call", "tokens"]
proof = "vc"
'''


def template(seller: str = PLACEHOLDER_SELLER, name: str = "Example Seller") -> str:
    """The starting ``pricebook.toml`` that ``pricebook init`` writes."""
    for value in (seller, name):
        if '"' in value or "\\" in value or any(ord(ch) < 0x20 for ch in value):
            raise SourceError("the seller and name cannot contain quotes, backslashes or control characters")
    return TEMPLATE.format(seller=seller, name=name)
