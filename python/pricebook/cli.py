"""The ``pricebook`` command.

Sellers:  init, build, lint, render.     Buyers: quote, check.
Building blocks: keygen, sign, digest, verify.     Help: explain.

Exit codes: 0 done (verified, quoted, holds); 1 refused (a reason code says why);
2 the command could not run (bad arguments, missing file, no network); 3 check only: the
receipt passed every check it could make, and what it could not is listed under outstanding.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from .canonical import MAX_RECEIPT_BYTES, canonicalize, digest, strict_parse
from .errors import PricebookError, ToolError
from .evaluate import evaluate
from .keys import b64url_decode, b64url_encode, key_id, trusted_keys
from .pin import parse_pin
from .prior import check_prior_usage
from .reasons import REASONS, closest, diagnose, explain, render_reasons_markdown
from .render import format_amount, render_markdown, render_receipt
from .schema import SPEC, _Fail, format_time, parse_time, validate_file, validate_pricebook, validate_request
from .verify import sign_pricebook, verify_file

SOURCE = "pricebook.toml"
PRIVATE_KEY = "pricebook.private.json"
CLOCK_ALLOWANCE_SECONDS = 60


# ---------------------------------------------------------------- helpers


def _read(path: str | Path) -> bytes:
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        raise ToolError(f"{path}: no such file") from None
    except IsADirectoryError:
        raise ToolError(f"{path} is a directory, not a file") from None


def _load(path: str | Path) -> Any:
    return strict_parse(_read(path))


def _body_of(document: Any) -> Any:
    return document["pricebook"] if isinstance(document, dict) and "signatures" in document else document


def _print(value: Any, pretty: bool) -> None:
    if pretty:
        print(json.dumps(value, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(canonicalize(value).decode("utf-8") + "\n")


def _note(text: str) -> None:
    print(text, file=sys.stderr)


def _time(text: str | None, flag: str = "--now") -> int:
    if text is None:
        return int(time.time())
    try:
        return parse_time(text)
    except _Fail:
        raise ToolError(f"{flag} {text} is not a time", "write YYYY-MM-DDTHH:MM:SSZ, for example 2027-01-05T18:10:00Z") from None


def _refused(reason: str, detail: str = "") -> None:
    """Say why something was refused and what to do, on standard error."""
    help_text = explain(reason)
    _note(f"refused: {reason}" + (f" ({detail})" if detail else ""))
    if help_text:
        _note(f"  {help_text['meaning']}\n  what to do: {help_text['fix']}")


def _new_key() -> tuple[dict[str, str], dict[str, str]]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    jwk = {"kty": "OKP", "crv": "Ed25519", "x": b64url_encode(public)}
    return {**jwk, "d": b64url_encode(seed)}, jwk


def _write_private(path: Path, private: dict[str, str]) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(json.dumps(private, indent=2) + "\n")


def _read_private(path: str | Path) -> tuple[bytes, dict[str, str]]:
    try:
        private = json.loads(_read(path))
        seed = b64url_decode(private["d"])
        public = {"kty": "OKP", "crv": "Ed25519", "x": private["x"]}
    except (ValueError, KeyError, TypeError):
        raise ToolError(f"{path} is not a private key written by pricebook init or keygen") from None
    if len(seed) != 32:
        raise ToolError(f"{path} is not an Ed25519 private key")
    return seed, public


# ---------------------------------------------------------------- sellers


def _init(args: argparse.Namespace) -> int:
    from .source import template

    folder = Path(args.dir)
    folder.mkdir(parents=True, exist_ok=True)
    source, key = folder / SOURCE, folder / PRIVATE_KEY
    if source.exists():
        raise ToolError(f"{source} already exists", "edit it, or run init in another directory")
    text = template(args.seller, args.name)
    if key.exists():
        _read_private(key)
        _note(f"kept the existing signing key {key}")
    else:
        private, _ = _new_key()
        _write_private(key, private)
    source.write_text(text)
    ignore = folder / ".gitignore"
    lines = ignore.read_text().splitlines() if ignore.exists() else []
    if PRIVATE_KEY not in lines and "*.private.json" not in lines:
        with ignore.open("a") as handle:
            handle.write(("\n" if lines and lines[-1] else "") + PRIVATE_KEY + "\n")
    print(f"wrote {source}         your prices: edit this")
    print(f"wrote {key}  your signing key: keep it secret, never commit it (it is in .gitignore)")
    print(f"\nnext: edit {SOURCE}, then run  pricebook build")
    return 0


def _previous_body(text: str | None, out: Path, book: str = "default") -> dict[str, Any] | None:
    """The body a new build replaces: from --previous, else whatever the output already holds."""
    from .fetch import book_path

    if text is None:
        existing = out / book_path(book)[1:]
        if not existing.exists():
            return None
        _note(f"replacing the pricebook in {existing} (pass --previous or --first to say otherwise)")
        text = str(existing)
    if text.startswith("https://"):
        from .fetch import fetch_pricebook

        return fetch_pricebook(text, book=book).pricebook
    document = _load(text)
    validate_file(document)
    return document["pricebook"]


def _build(args: argparse.Namespace) -> int:
    from .source import compile_source, parse_source, warnings

    now = _time(args.now)
    out = Path(args.out)
    from .fetch import book_path

    source = parse_source(_read(args.source))
    book = source.get("book", "default") if isinstance(source.get("book"), str) else "default"
    previous = None if args.first else _previous_body(args.previous, out, book)
    body = compile_source(source, now=now, previous=previous)
    book = body.get("book", "default")
    path = book_path(book)
    seed, public = _read_private(args.key)
    also = [_read_private(path) for path in args.also_key or []]
    signed = sign_pricebook(body, seed, *(more for more, _ in also))

    keys_path = out / ".well-known" / "pricebook-keys.json"
    key_set: dict[str, Any] = {"keys": []}
    if keys_path.exists():
        key_set = _load(keys_path)
        trusted_keys(key_set)
    for listed in (public, *(more for _, more in also)):
        if key_id(listed["x"]) not in trusted_keys(key_set):
            key_set = {**key_set, "keys": [*key_set["keys"], listed]}
    keys_bytes = (json.dumps(key_set, indent=2) + "\n").encode("utf-8")

    origin = body["seller"]["origin"]
    # PRICEBOOK.md pins the default book only (SPEC.md 2.1).
    page = render_markdown(body, origin + path).encode("utf-8") if book == "default" else None
    check = verify_file(signed, keys_bytes, parse_pin(page)["digest"] if page else None, origin, book)
    if check["result"] != "verified":  # pragma: no cover - a bug in this package if it happens
        raise ToolError(f"the signed file did not verify: {check['reason']}")

    (out / path[1:]).parent.mkdir(parents=True, exist_ok=True)
    (out / path[1:]).write_bytes(signed)
    keys_path.write_bytes(keys_bytes)
    if page is not None:
        (out / "PRICEBOOK.md").write_bytes(page)
    for warning in warnings(source, body, now=now):
        _note(f"warning: {warning}")
    named = "" if book == "default" else f", book {book}"
    print(f"built {body['seller'].get('name', origin)} pricebook{named}, serial {body['serial']}")
    print(f"  digest  {check['pricebook_digest']}")
    print(f"  valid   {body['valid_from']} until {body['valid_until']}")
    print(f"  items   {len(body['items'])}, prices in {body['asset']['code']}")
    print(f"\nupload the contents of {out}/ so that these addresses answer:")
    for address in (path, "/.well-known/pricebook-keys.json", *(("/PRICEBOOK.md",) if page is not None else ())):
        print(f"  {origin}{address}")
    flag = "" if book == "default" else f" --book {book}"
    print(f"\ntry it first:  pricebook quote {origin} {body['items'][0]['id']}=1{flag} --from-dir {out} --explain")
    return 0


def _kind(path: Path, data: bytes) -> str:
    if path.suffix == ".toml":
        return "source"
    if path.suffix == ".md" or data.startswith(b"---"):
        return "pin"
    try:
        value = json.loads(data)
    except ValueError:
        return "json"
    if isinstance(value, dict):
        for member, kind in (("signatures", "signed"), ("keys", "keys"), ("lines", "request"), ("outcome", "receipt"), ("items", "body")):
            if member in value:
                return kind
    return "json"


def _lint_one(path: Path, keys: str | None, origin: str | None, now: int) -> list[str]:
    """What there is to say about one file, as printable lines. A line starting "error" fails it."""
    from .source import SourceError, compile_source, parse_source, warnings

    data = _read(path)
    kind = _kind(path, data)
    notes: list[str] = []
    try:
        if kind == "source":
            source = parse_source(data)
            body = compile_source(source, now=now)
            return [f"warning: {w}" for w in warnings(source, body, now=now)]
        if kind == "pin":
            pin = parse_pin(data)
            return [f"note: pins {pin['digest']}"]
        document = strict_parse(data)
        if kind == "signed":
            if canonicalize(document) != data:
                raise PricebookError("non_canonical")
            validate_file(document)
            if keys:
                result = verify_file(data, _read(keys), None, origin)
                if result["result"] != "verified":
                    raise PricebookError(result["reason"])
            else:
                notes.append("note: the signature was not checked; give --keys to check it")
        elif kind == "keys":
            if not trusted_keys(document):
                notes.append("warning: the key set has no Ed25519 key, so nothing can verify against it")
        elif kind == "request":
            validate_request(document)
        elif kind == "body":
            validate_pricebook(document)
            notes.append("note: this is an unsigned body; publish it signed (pricebook build or sign)")
        elif kind == "receipt":
            notes.append("note: a receipt is checked by recomputing it: pricebook check")
        else:
            return ["error: not a pricebook, key set, request, receipt, PRICEBOOK.md or pricebook.toml"]
    except SourceError as exc:
        return [f"error: {exc.message}"] + ([f"  hint: {exc.hint}"] if exc.hint else [])
    except PricebookError as exc:
        out = [f"error: {exc.reason}" + (f" ({exc.detail})" if exc.detail else "")]
        help_text = explain(exc.reason)
        if help_text:
            out.append(f"  hint: {help_text['fix']}")
        return out
    return notes


def _lint(args: argparse.Namespace) -> int:
    now = _time(args.now)
    failed = False
    for name in args.files or [SOURCE]:
        problems = _lint_one(Path(name), args.keys, args.origin, now)
        errors = [line for line in problems if line.startswith("error")]
        failed = failed or bool(errors)
        print(f"{name}: " + ("refused" if errors else "ok"))
        for line in problems:
            print(f"  {line}")
    return 1 if failed else 0


def _explain(args: argparse.Namespace) -> int:
    if args.markdown:
        sys.stdout.write(render_reasons_markdown())
        return 0
    if not args.reason:
        for code, help_text in REASONS.items():
            print(f"{code:31} {help_text['meaning']}")
        return 0
    help_text = explain(args.reason)
    if help_text is None:
        guess = closest(args.reason, REASONS)
        raise ToolError(f"`{args.reason}` is not a reason code", f"did you mean `{guess}`?" if guess else "run pricebook explain to list them")
    print(f"{args.reason}  ({help_text['stage']})\n\n{help_text['meaning']}\n\nWhat to do: {help_text['fix']}")
    return 0


# ---------------------------------------------------------------- building blocks


def _keygen(args: argparse.Namespace) -> int:
    private, jwk = _new_key()
    # Refuse before writing anything, so a bad --public never leaves a private key behind.
    if not Path(args.public).resolve().parent.is_dir():
        raise ToolError(f"no folder for --public {args.public}")
    _write_private(Path(args.private), private)
    Path(args.public).write_text(json.dumps({"keys": [jwk]}, indent=2) + "\n")
    print(f"private key: {args.private} (keep secret)\npublic key set: {args.public} (publish at /.well-known/pricebook-keys.json)")
    return 0


def _sign(args: argparse.Namespace) -> int:
    body = _load(args.body)
    seed, _ = _read_private(args.key)
    also = [_read_private(path)[0] for path in args.also_key or []]
    Path(args.out).write_bytes(sign_pricebook(body, seed, *also))
    print(digest(body))
    return 0


def _digest(args: argparse.Namespace) -> int:
    print(digest(_body_of(_load(args.file))))
    return 0


def _summary(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "seller_origin": body["seller"]["origin"],
        "serial": body["serial"],
        "valid_from": body["valid_from"],
        "valid_until": body["valid_until"],
        "asset": dict(body["asset"]),
    }


def _verified_body(args: argparse.Namespace) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    pin = args.digest
    if getattr(args, "pin", None):
        pin = parse_pin(_read(args.pin))["digest"]
    result = verify_file(_read(args.file), _read(args.keys), pin, args.origin, args.book)
    body = result.pop("pricebook", None)
    if body is not None:
        result.update(_summary(body))
        result["origin_checked"] = args.origin is not None
    return body, result


def _verify(args: argparse.Namespace) -> int:
    _, result = _verified_body(args)
    _print(result, args.pretty)
    if result["result"] != "verified":
        _refused(result["reason"])
        return 1
    if args.origin is None:
        _note("note: give --origin with the origin the key set came from; without it the signature proves only that someone signed")
    return 0


# ---------------------------------------------------------------- buyers


def _pairs(values: list[str], flag: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for value in values:
        name, sep, rest = value.partition("=")
        if not sep or not name or not rest:
            example = "--claim partner=sha256:..." if flag == "--claim" else "api.call=1000"
            raise ToolError(f"`{value}`: expected name=value", f"for example {example}")
        if name in out:
            raise ToolError(f"`{name}` is given twice", "put the whole quantity for an item on one line")
        out[name] = rest
    return out


def _load_state(path: str | None) -> dict[str, Any]:
    if path is None or not Path(path).exists():
        return {}
    try:
        state = json.loads(_read(path))
    except ValueError:
        state = None
    if not isinstance(state, dict):
        raise ToolError(f"{path} is not a state file written by pricebook quote --state")
    return state


def _source_pricebook(args: argparse.Namespace) -> tuple[dict[str, Any], bytes | None, bytes | None, bytes | None]:
    """The verified body to quote against, the file and key bytes it was verified from, and the PRICEBOOK.md that pinned it."""
    if "://" in args.source:
        from .fetch import check_origin, directory_transport, fetch_pricebook

        origin = check_origin(args.source)
        if args.keys or args.unverified:
            raise ToolError("--keys and --unverified apply to a local file; an origin serves its own keys")
        transport = directory_transport(origin, args.from_dir) if args.from_dir else None
        state = _load_state(args.state)
        # Each book has its own serials (SPEC.md 10), so the state remembers each one apart.
        book = args.book or "default"
        remembered = origin if book == "default" else f"{origin} {book}"
        fetched = fetch_pricebook(origin, book=book, known=state.get(remembered), transport=transport)
        if args.state:
            state[remembered] = fetched.known
            Path(args.state).write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
        pin = "matches its PRICEBOOK.md" if fetched.pinned else "no PRICEBOOK.md"
        _note(f"verified {origin}: serial {fetched.pricebook['serial']} ({fetched.succession}), {pin}")
        return fetched.pricebook, fetched.file, fetched.keys, fetched.page
    if args.from_dir or args.state:
        raise ToolError("--from-dir and --state apply when the source is an https origin")
    if args.unverified:
        _note("warning: the pricebook signature was NOT checked")
        return _body_of(_load(args.source)), None, None, None
    if not args.keys:
        raise ToolError(
            "give --keys to verify the pricebook, or --unverified to skip the check",
            "or quote straight from the seller: pricebook quote https://seller.example item=quantity",
        )
    args.file = args.source
    body, result = _verified_body(args)
    if body is None:
        raise PricebookError(result["reason"])
    if args.origin is None:
        _note("note: --origin was not given, so the key set was not tied to the seller")
    return body, _read(args.source), _read(args.keys), _read(args.pin) if args.pin else None


def _quote(args: argparse.Namespace) -> int:
    from .request import build_request

    body, file, keys, page = _source_pricebook(args)
    order = args.order
    from_file = len(order) == 1 and "=" not in order[0]
    if from_file:
        if args.claim or args.prior or args.cap or args.now:
            raise ToolError("--claim, --prior, --cap and --now build a request; a request file already says all of that")
        request = _load(order[0])
    elif not order:
        items = ", ".join(item["id"] for item in body["items"])
        raise ToolError("say what to buy", f"for example {body['items'][0]['id']}=1; this pricebook has: {items}")
    else:
        request = build_request(
            body,
            list(_pairs(order, "item").items()),
            mode="cap" if args.cap else "final",
            claims=_pairs(args.claim, "--claim"),
            prior=_pairs(args.prior, "--prior"),
            evaluated_at=_time(args.now) if args.now else None,
        )
    receipt = evaluate(body, request)
    if args.save:
        if file is None or keys is None:
            raise ToolError("--save keeps a verified pricebook; drop --unverified")
        folder = Path(args.save)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "pricebook.json").write_bytes(file)
        (folder / "pricebook-keys.json").write_bytes(keys)
        (folder / "request.json").write_bytes(canonicalize(request))
        (folder / "receipt.json").write_bytes(canonicalize(receipt))
        # check reads a PRICEBOOK.md in the folder as the pin, so one left from an earlier save must go.
        if page is not None:
            (folder / "PRICEBOOK.md").write_bytes(page)
        elif (folder / "PRICEBOOK.md").is_file():
            (folder / "PRICEBOOK.md").unlink()
        saved = "pricebook.json, pricebook-keys.json, request.json, receipt.json and PRICEBOOK.md" if page is not None else (
            "pricebook.json, pricebook-keys.json, request.json and receipt.json"
        )
        _note(f"saved {saved} in {folder}/")
    if args.explain:
        sys.stdout.write(render_receipt(body, receipt))
    else:
        _print(receipt, args.pretty)
    _note(f"receipt_digest: {digest(receipt)}")
    if receipt["outcome"] == "quoted" and "usage" in body.get("profiles", []):
        for asked, priced in zip(request["lines"], receipt["lines"]):
            if priced["model"] == "graduated" and "prior_quantity" not in asked:
                item = priced["item"]
                fix = f"add \"prior_quantity\" to the {item} line of the request" if from_file else f"give it with --prior {item}=N"
                _note(f"note: {item} is priced by band and no prior usage was given, so this quote assumes none this billing period;")
                _note(f"  it holds only if the seller's record agrees (SPEC.md 9.6). If you have used some, {fix}")
    if receipt["outcome"] != "quoted":
        _refused(receipt["reason"], diagnose(body, request, receipt))
        return 1
    return 0


def _check(args: argparse.Namespace) -> int:
    """Recompute a receipt someone else produced and say whether it holds (SPEC.md section 9.3).

    Two questions are answered separately: does the receipt recompute (true forever, once it
    is), and is the quote live now. ``--historical`` asks only the first. What this cannot see
    (entitlement evidence, the prior usage every graduated line assumed, including lines that left
    it out and so assumed none) is listed under ``outstanding``. ``--prior ITEM=N`` gives the
    seller's figure for an item's prior usage and does that check (SPEC.md 9.6).

    The result is ``holds`` (exit 0) when nothing is outstanding, ``incomplete`` (exit 3) when
    every check that could be made passed and something is outstanding, and ``failed`` (exit 1)
    otherwise, with ``failed_step`` naming the step of SPEC.md 9.3 that failed.
    """
    if Path(args.file).is_dir():
        if args.request or args.receipt:
            raise ToolError("give a folder written by pricebook quote --save, or three files, not both")
        folder = Path(args.file)
        args.file, args.request, args.receipt = (str(folder / name) for name in ("pricebook.json", "request.json", "receipt.json"))
        args.keys = args.keys or str(folder / "pricebook-keys.json")
        # The seller's PRICEBOOK.md pins the pricebook (SPEC.md 2.1). --pin or --digest, when given, replace it.
        if args.pin is None and args.digest is None and (folder / "PRICEBOOK.md").is_file():
            args.pin = str(folder / "PRICEBOOK.md")
    if not (args.request and args.receipt and args.keys):
        raise ToolError("check needs the pricebook, the request, the receipt and --keys", "or a folder written by pricebook quote --save")
    body, result = _verified_body(args)
    if body is None:
        _print(result, args.pretty)
        _refused(result["reason"])
        return 1
    request = _load(args.request)
    receipt = evaluate(body, request)
    expected = canonicalize(receipt)
    claimed = _read(args.receipt)
    # Compared as bytes first, so a receipt need not be parsed at all (SPEC.md 9.3 step 3). One
    # that is parsed is read with the receipt limit of section 9.4, not the 1 MiB of section 3.1.
    recomputes = claimed.rstrip(b"\r\n") == expected
    if not recomputes:
        try:
            recomputes = canonicalize(strict_parse(claimed, max_bytes=MAX_RECEIPT_BYTES)) == expected
        except PricebookError:
            recomputes = False
    out: dict[str, Any] = {
        "recomputes": recomputes,
        "receipt_digest": digest(receipt),
        "pricebook_digest": receipt["pricebook_digest"],
        "request_digest": receipt["request_digest"],
        "outcome": receipt["outcome"],
        "reason": receipt["reason"],
        "origin_checked": args.origin is not None,
        "pin_checked": bool(args.pin or args.digest),
    }
    outstanding: list[dict[str, Any]] = []
    live: bool | None = None
    if receipt["outcome"] == "quoted":
        out.update(
            seller_origin=receipt["seller_origin"],
            serial=receipt["serial"],
            asset=receipt["asset"],
            mode=receipt["mode"],
            total=receipt["total"],
            evaluated_at=receipt["evaluated_at"],
            expires_at=receipt["expires_at"],
        )
        if not args.historical:
            now = _time(args.now)
            starts = parse_time(receipt["evaluated_at"])
            ends = starts + body["quote_ttl_seconds"]  # not read back from expires_at, which can fall in year 9999
            live = starts - CLOCK_ALLOWANCE_SECONDS <= now < ends
            out["checked_at"] = format_time(now)
        for claim in request.get("entitlements", []):
            outstanding.append({"check": "entitlement_evidence", "entitlement": claim["id"], "proof_digest": claim["proof_digest"]})
        # Every graduated line of a usage receipt, stated or not: leaving prior_quantity out
        # states 0 (SPEC.md 9.6). Without the usage profile there is nothing to check.
        recorded = _pairs(args.prior, "--prior")
        if recorded:
            out["prior_usage"] = check_prior_usage(body, request, receipt, recorded)
        for asked, priced in zip(request["lines"], receipt["lines"]):
            if "prior_quantity" in priced and priced["item"] not in recorded:
                prior = priced["prior_quantity"]
                outstanding.append({"check": "prior_usage", "item": priced["item"], "prior_quantity": prior, "stated": "prior_quantity" in asked})
    elif args.prior:
        raise ToolError("--prior checks the prices of a quoted receipt; this one was rejected")
    out["live"] = live
    out["outstanding"] = outstanding
    wrong_prior = [entry for entry in out.get("prior_usage", []) if not entry["passes"]]
    passes = recomputes and (args.historical or receipt["outcome"] != "quoted" or bool(live)) and not wrong_prior
    result = "failed" if not passes else "incomplete" if outstanding else "holds"
    out = {"result": result, **out}
    if not recomputes:
        out["failed_step"] = 3
        out["problem"] = "the receipt is not what this pricebook and request produce"
    elif live is False:
        out["failed_step"] = 4
        out["problem"] = "the quote is not live at the time checked: it has expired, or it is dated in the future"
    elif wrong_prior:
        out["failed_step"] = 6
        entry = wrong_prior[0]
        if "rejected" in entry:
            out["problem"] = f"with the seller's figures for prior usage the order cannot be priced: {entry['rejected']} (SPEC.md 9.6)"
        else:
            out["problem"] = (
                f"prior usage of {entry['item']}: the receipt states {entry['stated']}, the seller's figure is {entry['recorded']}, "
                f"which prices the line at {entry['net_at_recorded']}, not {entry['net']} (SPEC.md 9.6)"
            )
    _print(out, args.pretty)
    if passes and receipt["outcome"] == "quoted":
        _note(f"{result}: {format_amount(receipt['total'], receipt['asset']['scale'])} {receipt['asset']['code']}, {receipt['mode']}")
    if passes and outstanding:
        _note(f"{len(outstanding)} thing(s) a recomputation cannot see are listed under outstanding; check them before relying on the quote")
    if not (args.pin or args.digest):
        _note("note: no PRICEBOOK.md or --digest was given, so the pricebook was not tied to the fingerprint the seller publishes")
    if args.origin is None:
        _note("note: --origin was not given, so the key set was not tied to the seller")
    return 1 if not passes else 3 if outstanding else 0


def _render(args: argparse.Namespace) -> int:
    page = render_markdown(_body_of(_load(args.file)), args.url)
    # The pin must read back, or every buyer would refuse the page (SPEC.md 2.1).
    try:
        parse_pin(page)
    except PricebookError as exc:
        raise ToolError(f"--url {args.url} cannot go in a PRICEBOOK.md pin ({exc.reason})", "give the https URL where the signed JSON is published") from exc
    sys.stdout.write(page)
    return 0


# ---------------------------------------------------------------- parser


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pricebook",
        description="Publish a signed price list, or get a quote you can prove. Spec pricebook.md/0.2.",
        epilog="Start here: pricebook init (to sell), or pricebook quote https://seller.example item=1 (to buy).",
    )
    from . import __version__

    parser.add_argument("--version", action="version", version=f"pricebook {__version__} (spec {SPEC})")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def verification(sub: argparse.ArgumentParser, keys_required: bool) -> None:
        sub.add_argument("--keys", required=keys_required, help="seller JWK Set")
        sub.add_argument("--origin", help="origin the key set was fetched from, e.g. https://seller.example")
        sub.add_argument("--book", help="which of the origin's pricebooks this is, or is to be fetched as (default: its default book)")
        sub.add_argument("--pin", help="PRICEBOOK.md whose front matter pins the digest")
        sub.add_argument("--digest", help="expected pricebook digest (sha256:...)")
        sub.add_argument("--pretty", action="store_true", help="indent the output")

    init = commands.add_parser("init", help="start a pricebook: write pricebook.toml and a signing key")
    init.add_argument("--seller", default="https://seller.example", help="the https origin you will publish from (default https://seller.example)")
    init.add_argument("--name", default="Example Seller", help="your name as buyers should see it (default Example Seller)")
    init.add_argument("--dir", default=".", help="where to write (default: here)")
    init.set_defaults(run=_init)

    build = commands.add_parser("build", help="compile pricebook.toml, sign it, and write the files to publish")
    build.add_argument("--source", default=SOURCE, help=f"default {SOURCE}")
    build.add_argument("--key", default=PRIVATE_KEY, help=f"default {PRIVATE_KEY}")
    build.add_argument("--out", default="site", help="output folder (default site)")
    build.add_argument("--previous", help="the published pricebook this replaces: a file, or the seller's https origin")
    build.add_argument("--first", action="store_true", help="build serial 1 even if the output folder holds a pricebook")
    build.add_argument("--now", help="build as if at this time (YYYY-MM-DDTHH:MM:SSZ)")
    build.add_argument("--also-key", action="append", metavar="KEY", help="sign with this private key too, as when rotating keys (repeatable)")
    build.set_defaults(run=_build)

    lint = commands.add_parser("lint", help="check pricebook.toml or any pricebook file and say what to fix")
    lint.add_argument("files", nargs="*", help=f"files to check (default {SOURCE})")
    lint.add_argument("--keys", help="also verify a signed pricebook against this key set")
    lint.add_argument("--origin", help="the origin the key set belongs to")
    lint.add_argument("--now", help="build pricebook.toml as if at this time, to see whether it would already be expired; a signed file is not judged by time")
    lint.set_defaults(run=_lint)

    explain_cmd = commands.add_parser("explain", help="what a reason code means and what to do about it")
    explain_cmd.add_argument("reason", nargs="?", help="a reason code; omit to list them all")
    explain_cmd.add_argument("--markdown", action="store_true", help="print docs/REASONS.md")
    explain_cmd.set_defaults(run=_explain)

    quote = commands.add_parser("quote", help="price an order, from a seller's origin or from files you hold")
    quote.add_argument("source", help="the seller's https origin, or a signed pricebook.json")
    quote.add_argument("order", nargs="*", help="item=quantity ..., or one request.json")
    quote.add_argument("--claim", action="append", default=[], metavar="ID=DIGEST", help="an entitlement you have proved, with its evidence digest")
    quote.add_argument("--prior", action="append", default=[], metavar="ITEM=N", help="your prior usage of a graduated item this period, for a pricebook that counts usage: the billable units of final receipts the seller has already accepted (SPEC.md 8.3)")
    quote.add_argument("--cap", action="store_true", help="ask for a not-to-exceed quote")
    quote.add_argument("--now", help="date the request at this time instead of now")
    quote.add_argument("--from-dir", metavar="DIR", help="answer for the origin from this local folder instead of the network")
    quote.add_argument("--state", metavar="FILE", help="remember accepted pricebooks in FILE and refuse rollbacks")
    quote.add_argument("--save", metavar="DIR", help="keep the pricebook, keys, request, receipt and any PRICEBOOK.md in DIR")
    quote.add_argument("--explain", action="store_true", help="print a breakdown for people instead of the receipt")
    quote.add_argument("--unverified", action="store_true", help="skip signature verification of a local file")
    verification(quote, False)
    quote.set_defaults(run=_quote)

    check = commands.add_parser("check", help="recompute a receipt and say whether it holds")
    check.add_argument("file", help="signed pricebook.json, or a folder written by quote --save (its PRICEBOOK.md, if any, is the pin)")
    check.add_argument("request", nargs="?", help="quote request JSON")
    check.add_argument("receipt", nargs="?", help="the receipt to check")
    verification(check, False)
    check.add_argument("--now", help="check the quote's lifetime at this time instead of the system clock")
    check.add_argument("--historical", action="store_true", help="skip the check that the quote is live (SPEC.md 9.5); everything else is still checked and reported")
    check.add_argument("--prior", action="append", default=[], metavar="ITEM=N", help="the seller's figure for the buyer's prior usage of a graduated item, just before it accepts this receipt; checks the price against it (SPEC.md 9.6)")
    check.set_defaults(run=_check)

    render = commands.add_parser("render", help="write PRICEBOOK.md for a pricebook to standard output")
    render.add_argument("file")
    render.add_argument("--url", required=True, help="https URL where the signed JSON is published")
    render.set_defaults(run=_render)

    keygen = commands.add_parser("keygen", help="create an Ed25519 signing key and its public key set")
    keygen.add_argument("--private", required=True, help="path for the private JWK (must not exist)")
    keygen.add_argument("--public", required=True, help="path for the public JWK Set")
    keygen.set_defaults(run=_keygen)

    sign = commands.add_parser("sign", help="sign a pricebook body and write the canonical signed file")
    sign.add_argument("body", help="pricebook body JSON (any formatting)")
    sign.add_argument("--key", required=True, help="private JWK")
    sign.add_argument("--out", required=True, help="path for the signed pricebook.json")
    sign.add_argument("--also-key", action="append", metavar="KEY", help="sign with this private key too, as when rotating keys (repeatable)")
    sign.set_defaults(run=_sign)

    digest_cmd = commands.add_parser("digest", help="print the pricebook digest of a body or signed file")
    digest_cmd.add_argument("file")
    digest_cmd.set_defaults(run=_digest)

    verify = commands.add_parser("verify", help="verify a signed pricebook file")
    verify.add_argument("file")
    verification(verify, True)
    verify.set_defaults(run=_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.run(args)
    except PricebookError as exc:
        _refused(exc.reason, exc.detail)
        return 1
    except ToolError as exc:
        _note(f"error: {exc.message}" + (f"\n  hint: {exc.hint}" if exc.hint else ""))
        return 2
    except OSError as exc:
        # A file that could not be read or written: the command could not run.
        _note(f"error: {exc.strerror or exc}" + (f": {exc.filename}" if exc.filename else ""))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
