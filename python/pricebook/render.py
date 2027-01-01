"""Render the human-readable PRICEBOOK.md from a pricebook body.

The Markdown is a derived view. Nothing in it is authoritative except the front matter pin, and
the pin only points at the signed JSON. Generate this file; do not edit prices in it by hand.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from .canonical import digest
from .schema import SPEC, validate_pricebook


def printable(text: str) -> str:
    """``text`` on one line, with every character that would be acted on instead of shown replaced.

    A seller's name is free text (SPEC.md 4), signed as the seller wrote it. Printed raw, a line
    break in it starts a line of its own, an escape sequence rewrites the terminal, and a
    bidirectional control reorders what surrounds it. Control and format characters and line
    separators become U+FFFD. The two joiners stay, since ordinary words and emoji need them.
    """
    return "".join(
        "\ufffd" if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp") and char not in "\u200c\u200d" else char
        for char in text
    )


def format_amount(amount: str, scale: int) -> str:
    """Write an atomic-unit amount as a decimal string using integer arithmetic only."""
    digits = amount.rjust(scale + 1, "0")
    if scale == 0:
        return digits
    return digits[:-scale] + "." + digits[-scale:]


def _price(item: dict[str, Any], asset: dict[str, Any]) -> str:
    code, scale = asset["code"], asset["scale"]
    unit = item.get("unit", "unit")
    if item["model"] == "fixed":
        text = f"{format_amount(item['amount'], scale)} {code}"
        return text + (f" per {item['period']}" if "period" in item else "")
    per = "" if item["per"] == "1" else f"{int(item['per']):,} "
    if item["model"] == "per_unit":
        return f"{format_amount(item['amount'], scale)} {code} per {per}{unit}"
    parts = []
    lower = 1
    for band in item["bands"]:
        span = f"{lower:,}+" if band["up_to"] is None else f"{lower:,} to {int(band['up_to']):,}"
        parts.append(f"{span}: {format_amount(band['amount'], scale)} {code} per {per}{unit}")
        if band["up_to"] is not None:
            lower = int(band["up_to"]) + 1
    return "<br>".join(parts)


def _notes(item: dict[str, Any], asset: dict[str, Any]) -> str:
    notes = []
    if item["model"] == "graduated":
        notes.append("each band prices only the units inside it")
    if item["model"] == "volume":
        notes.append("the band reached prices every unit")
    if "minimum_quantity" in item:
        notes.append(f"billed for at least {int(item['minimum_quantity']):,}")
    for key, label in (("minimum_charge", "minimum charge"), ("maximum_charge", "maximum charge")):
        if key in item:
            notes.append(f"{label} {format_amount(item[key], asset['scale'])} {asset['code']}")
    return "; ".join(notes)


def render_markdown(body: dict[str, Any], url: str) -> str:
    """Return the text of a PRICEBOOK.md that pins ``body`` as published at ``url``."""
    validate_pricebook(body)
    asset = body["asset"]
    seller = printable(body["seller"].get("name", body["seller"]["origin"]))
    out = [
        "---",
        f'pricebook_spec: "{SPEC}"',
        f'pricebook_url: "{url}"',
        f'pricebook_digest: "{digest(body)}"',
        "---",
        "",
        f"# {seller} pricebook",
        "",
        "This page is a summary for readers. It is not the price list. The price list is the signed",
        "file named in the front matter above, and a quote is whatever a conforming evaluator computes",
        "from that file. If this page and that file disagree, the file is right.",
        "",
        f"- Seller: `{body['seller']['origin']}`",
        f"- Serial: {body['serial']}",
        f"- Valid from {body['valid_from']} until {body['valid_until']} (exclusive)",
        f"- Asset: {asset['code']}, amounts in units of 10^-{asset['scale']}",
        f"- A quote stays good for {body['quote_ttl_seconds']:,} seconds",
        "",
        "## Items",
        "",
        "| Item | Model | Price | Notes |",
        "|---|---|---|---|",
    ]
    for item in body["items"]:
        out.append(f"| `{item['id']}` | {item['model']} | {_price(item, asset)} | {_notes(item, asset)} |")
    entitlements = body.get("entitlements", [])
    if entitlements:
        out += ["", "## Entitlements", "", "| Entitlement | Discount | Applies to |", "|---|---|---|"]
        for entitlement in entitlements:
            bps = entitlement["discount_bps"]
            percent = f"{bps // 100}.{bps % 100:02d}%"
            items = ", ".join(f"`{item_id}`" for item_id in entitlement["items"])
            out.append(f"| `{entitlement['id']}` | {percent} | {items} |")
        out += ["", "One entitlement applies per line: the largest discount the buyer has proved."]
    return "\n".join(out) + "\n"


def _exact(numerator: int, per: int, scale: int) -> str:
    """``numerator / per`` smallest units as a decimal when ``per`` is a power of ten, else ``None``."""
    text = str(per)
    if text != "1" + "0" * (len(text) - 1):
        return ""
    places = scale + len(text) - 1
    out = format_amount(str(numerator), places)
    if "." in out:
        whole, fraction = out.split(".")
        fraction = fraction.rstrip("0").ljust(scale, "0")
        out = whole + ("." + fraction if fraction else "")
    return out


def _period(period: str) -> str:
    """``P1M`` as "monthly", ``P3M`` as "every 3 months"."""
    count, unit = int(period[1:-1]), {"D": "day", "W": "week", "M": "month", "Y": "year"}[period[-1]]
    if count == 1:
        return {"day": "daily", "week": "weekly", "month": "monthly", "year": "yearly"}[unit]
    return f"every {count} {unit}s"


def _rate(amount: str, per: str, unit: str, asset: dict[str, Any]) -> str:
    exact = _exact(int(amount), int(per), asset["scale"])
    if exact:
        return f"{exact} {asset['code']}/{unit}"
    return f"{format_amount(amount, asset['scale'])} {asset['code']} per {int(per):,} {unit}"


def render_receipt(body: dict[str, Any], receipt: dict[str, Any]) -> str:
    """A plain-text breakdown of a receipt for people. The receipt itself stays the record.

    Rates are shown exactly. Band subtotals are shown before the line is rounded, so they can
    add up to a little more or less than the line; the line amount is the one that is charged.
    """
    asset = body["asset"]
    code, scale = asset["code"], asset["scale"]

    def money(amount: str | int) -> str:
        return format_amount(str(amount), scale)

    seller = printable(body["seller"].get("name", body["seller"]["origin"]))
    out = [f"{seller} ({body['seller']['origin']}), pricebook serial {body['serial']}, prices in {code}"]
    if receipt["outcome"] != "quoted":
        out.append(f"Refused: {receipt['reason']}")
        return "\n".join(out) + "\n"
    items = {item["id"]: item for item in body["items"]}
    rows: list[tuple[str, str]] = []
    for line in receipt["lines"]:
        item = items[line["item"]]
        unit = item.get("unit", "unit")
        quantity = int(line["quantity"])
        if line["model"] == "fixed":
            rows.append((f"{line['item']}  fee" + (f", {_period(line['period'])}" if "period" in line else ""), money(line["gross"])))
        else:
            billable = int(line["billable_quantity"])
            head = f"{line['item']}  {quantity:,} {unit}"
            if billable != quantity:
                head += f", billed as {billable:,}"
            if line.get("prior_quantity", "0") != "0":
                head += f", after {int(line['prior_quantity']):,} already used"
            if line["model"] == "per_unit":
                rows.append((f"{head} at {_rate(item['amount'], line['per'], unit, asset)}", money(line["gross"])))
            else:
                rows.append((f"{head}, {line['model']}", ""))
                for band in line["bands"]:
                    subtotal = _exact(int(band["quantity"]) * int(band["amount"]), int(line["per"]), scale)
                    rows.append((f"    band {band['band']}: {int(band['quantity']):,} at {_rate(band['amount'], line['per'], unit, asset)}", subtotal))
                rows.append(("    line, rounded to the smallest unit", money(line["gross"])))
            for key, label in (("minimum_charge", "minimum charge"), ("maximum_charge", "maximum charge")):
                if key in item and line["gross"] == item[key]:
                    rows.append((f"    {label} applies", ""))
        if line["discount_bps"] or "entitlement" in line:
            bps = line["discount_bps"]
            rows.append((f"    {line.get('entitlement', 'discount')}: -{bps // 100}.{bps % 100:02d}%", "-" + money(line["discount"])))
    width = max(len(label) for label, _ in rows) + 2
    figures = max([len(value) for _, value in rows] + [len(money(receipt["total"]))])
    for label, value in rows:
        out.append(f"  {label.ljust(width)}{value.rjust(figures)}")
    out.append(f"  {'Total'.ljust(width)}{money(receipt['total']).rjust(figures)} {code}")
    kind = "not to exceed" if receipt["mode"] == "cap" else "final"
    out.append(f"Quote ({kind}) good from {receipt['evaluated_at']} until {receipt['expires_at']}.")
    return "\n".join(out) + "\n"
