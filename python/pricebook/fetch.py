"""Fetch a seller's pricebook and check it, in one call (SPEC.md sections 2, 6 and 10).

Everything else in this package works on bytes already in hand and opens no socket. This
module is the one exception, and it is opt-in: nothing imports it unless you do.

    from pricebook.fetch import fetch_quote

    quote = fetch_quote("https://seller.example", {"api.call": 2500})
    print(quote.total_text)        # "12.50 USD"

``fetch_pricebook`` does the steps a careful buyer would otherwise write by hand:

1. Read the key set from ``<origin>/.well-known/pricebook-keys.json``. Redirects are refused,
   so the keys can only come from the origin that was asked.
2. Read the signed file from ``<origin>/.well-known/pricebook.json``, or for a book other than
   the default from ``<origin>/.well-known/pricebook/<book>.json``.
3. For the default book, read ``<origin>/PRICEBOOK.md`` if there is one and take the digest
   it pins. A missing file is fine. A file that is present and malformed is a refusal, not a
   skip.
4. Verify: canonical bytes, schema, origin, book, pinned digest, signature, ``min_serial``.
5. Compare with the last pricebook accepted from this origin, if the caller remembers one,
   and refuse a rollback.

Nothing is read from a URL that the fetched content supplies. In particular the pricebook is
not fetched from ``pricebook_url`` in the pin: the pin's digest is checked against the file at
the well-known address, and a seller keeps the two in step.
"""

from __future__ import annotations

import functools
import http.client
import io
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .canonical import MAX_BYTES, digest
from .errors import PricebookError, ToolError
from .evaluate import evaluate
from .pin import parse_pin
from .render import format_amount, printable
from .request import Lines, build_request
from .schema import DEFAULT_BOOK, _Fail, _origin, is_book_name
from .succession import check_succession
from .verify import verify_file

PRICEBOOK_PATH = "/.well-known/pricebook.json"
KEYS_PATH = "/.well-known/pricebook-keys.json"
PIN_PATH = "/PRICEBOOK.md"


def book_path(book: str = DEFAULT_BOOK) -> str:
    """Where a book's signed file is served, under its origin (SPEC.md 4.8)."""
    if not is_book_name(book):
        raise ToolError(f"`{book}` is not a book name", "a book is lower-case letters, digits and hyphens, at most 32")
    return PRICEBOOK_PATH if book == DEFAULT_BOOK else f"/.well-known/pricebook/{book}.json"

Transport = Callable[[str], "tuple[int, bytes]"]
"""Takes a URL and returns the HTTP status and the body. Raises :class:`FetchError` on failure."""


class FetchError(ToolError):
    """The network, not the pricebook, is the problem: no answer, a redirect, an error status."""


@dataclass(frozen=True)
class Fetched:
    """A pricebook that was fetched from its seller and passed every check."""

    origin: str
    book: str
    pricebook: dict[str, Any]
    pricebook_digest: str
    key_id: str
    succession: str
    """``first``, ``unchanged`` or ``advanced``, compared with what the caller remembered."""
    pinned: bool
    """Whether the seller serves a PRICEBOOK.md whose pin was checked."""
    file: bytes
    keys: bytes
    page: bytes | None = None
    """The PRICEBOOK.md that pinned the pricebook, when one was read."""

    @property
    def known(self) -> dict[str, Any]:
        """What to remember and pass back as ``known`` next time, to refuse a rollback."""
        return {"serial": self.pricebook["serial"], "digest": self.pricebook_digest}


@dataclass(frozen=True)
class Quote:
    """A fetched pricebook, the request made against it, and the receipt."""

    fetched: Fetched
    request: dict[str, Any]
    receipt: dict[str, Any]

    @property
    def ok(self) -> bool:
        return self.receipt["outcome"] == "quoted"

    @property
    def reason(self) -> str:
        return self.receipt["reason"]

    @property
    def total(self) -> str | None:
        """The total in the asset's smallest unit, as a string of digits, or ``None`` if refused."""
        return self.receipt.get("total")

    @property
    def total_text(self) -> str | None:
        """The total for display, such as ``"8.98 USD"``. Never parse this back into a number."""
        if not self.ok:
            return None
        asset = self.receipt["asset"]
        return f"{format_amount(self.receipt['total'], asset['scale'])} {asset['code']}"

    @property
    def receipt_digest(self) -> str:
        return digest(self.receipt)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise FetchError(f"{req.full_url} answered with a redirect ({code})", "a seller's files are served by the seller's own origin; redirects are not followed")


class _Deadline:
    """``timeout`` seconds for one file, however many reads it takes.

    A socket timeout alone starts again at every byte that arrives, so a server sending one
    byte at a time would hold its reader for as long as it liked.
    """

    def __init__(self, timeout: float) -> None:
        self._ends = time.monotonic() + timeout

    def remaining(self) -> float:
        left = self._ends - time.monotonic()
        if left <= 0:
            raise TimeoutError("timed out")
        return left


class _DeadlineReader(io.RawIOBase):
    """The bytes a socket receives until the deadline."""

    def __init__(self, sock: socket.socket, raw: Any, deadline: _Deadline) -> None:
        self._sock, self._raw, self._deadline = sock, raw, deadline

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int | None:
        self._sock.settimeout(self._deadline.remaining())
        return self._raw.readinto(buffer)

    def close(self) -> None:
        self._raw.close()
        super().close()


class _DeadlineResponse(http.client.HTTPResponse):
    def __init__(self, sock: socket.socket, *args: Any, deadline: _Deadline, **kwargs: Any) -> None:
        super().__init__(sock, *args, **kwargs)
        self.fp = io.BufferedReader(_DeadlineReader(sock, self.fp.detach(), deadline))


def _connection(host: str, *, timeout: float, context: ssl.SSLContext, **kwargs: Any) -> http.client.HTTPSConnection:
    """A connection for one request, all of it held to one deadline from now."""
    connection = http.client.HTTPSConnection(host, timeout=timeout, context=context, **kwargs)
    deadline = _Deadline(timeout)

    def connect(address: Any, _timeout: Any, source: Any = None) -> socket.socket:
        # As socket.create_connection, whose timeout is for each address it tries.
        failure = OSError("the name has no address")
        for family, kind, protocol, _, target in socket.getaddrinfo(address[0], address[1], type=socket.SOCK_STREAM):
            sock = socket.socket(family, kind, protocol)
            try:
                if source:
                    sock.bind(source)
                sock.settimeout(deadline.remaining())
                sock.connect(target)
                sock.settimeout(deadline.remaining())
                return sock
            except OSError as exc:
                sock.close()
                failure = exc
        raise failure

    # The attribute http.client opens its socket with. The TLS handshake and the request that
    # follow are bounded by the timeout the socket is left with.
    connection._create_connection = connect  # type: ignore[attr-defined]
    connection.response_class = functools.partial(_DeadlineResponse, deadline=deadline)  # type: ignore[assignment]
    return connection


class _DeadlineHandler(urllib.request.HTTPSHandler):
    def __init__(self, context: ssl.SSLContext) -> None:
        super().__init__(context=context)
        self._connect = functools.partial(_connection, context=context)

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(self._connect, req)  # type: ignore[arg-type]


def https_transport(timeout: float = 10.0, context: ssl.SSLContext | None = None) -> Transport:
    """A transport that makes real HTTPS requests with the standard library.

    ``timeout`` is the seconds one file may take, from connecting to its last byte (a name
    lookup is left to the system). Up to three files are read for one pricebook.
    Certificates are checked against the system trust store unless ``context`` says otherwise.
    Redirects are refused. At most 1 MiB and one byte is read, so an oversized file is noticed
    without being downloaded. It connects wherever the name leads, private addresses included:
    see :func:`check_origin`.
    """
    opener = urllib.request.build_opener(_NoRedirect, _DeadlineHandler(context or ssl.create_default_context()))

    def get(url: str) -> tuple[int, bytes]:
        if not url.startswith("https://"):
            raise FetchError(f"{url} is not an https URL")
        request = urllib.request.Request(url, headers={"Accept": "application/json, text/markdown;q=0.9, */*;q=0.1", "User-Agent": "pricebook-md"})
        try:
            with opener.open(request, timeout=timeout) as response:
                data = response.read(MAX_BYTES + 1)
                if response.length and len(data) <= MAX_BYTES:
                    raise http.client.IncompleteRead(data, response.length)
                return response.status, data
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code, b""
        except FetchError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as exc:
            reason = printable(str(getattr(exc, "reason", exc)))[:200]
            raise FetchError(f"could not reach {url}: {reason}", "check the origin and your connection") from None

    return get


def directory_transport(origin: str, directory: str | Path) -> Transport:
    """A transport that answers for ``origin`` from files in ``directory``. No network is used.

    ``<origin>/.well-known/pricebook.json`` is read from ``directory/.well-known/pricebook.json``
    and so on. It is for trying a pricebook before uploading it, and for tests.
    """
    root = Path(directory)

    def get(url: str) -> tuple[int, bytes]:
        if not url.startswith(origin + "/"):
            raise FetchError(f"{url} is not under {origin}")
        relative = url[len(origin) + 1 :]
        book = relative.removeprefix(".well-known/pricebook/").removesuffix(".json")
        if relative not in (PRICEBOOK_PATH[1:], KEYS_PATH[1:], PIN_PATH[1:]) and not (
            relative == f".well-known/pricebook/{book}.json" and is_book_name(book) and book != DEFAULT_BOOK
        ):
            return 404, b""
        path = root / relative
        if not path.is_file():
            return 404, b""
        with path.open("rb") as handle:
            return 200, handle.read(MAX_BYTES + 1)

    return get


def check_origin(origin: Any) -> str:
    """Return ``origin`` if it is a seller origin, or raise :class:`ToolError` saying what one looks like.

    This is about its form only. ``https://localhost`` and private addresses are origins, and a
    public name can lead to one. A service that fetches from origins strangers give it must
    restrict where they may lead itself: see docs/security.md.
    """
    try:
        _origin(origin)
    except _Fail:
        hint = "an origin is https:// and a lower-case host name, with no path: https://seller.example"
        if isinstance(origin, str):
            tidy = origin.strip().rstrip("/").lower()
            try:
                _origin(tidy)
                hint = f"did you mean {tidy} ?"
            except _Fail:
                pass
        raise ToolError(f"`{origin}` is not a seller origin", hint) from None
    return origin


def _get(transport: Transport, url: str, *, optional: bool = False) -> bytes | None:
    status, data = transport(url)
    if status == 404 and optional:
        return None
    if status != 200:
        hint = "the seller does not publish a pricebook at this origin" if status == 404 else ""
        raise FetchError(f"{url} answered {status}", hint)
    if len(data) > MAX_BYTES:
        raise PricebookError("too_large", url)
    return data


def fetch_pricebook(
    origin: str,
    *,
    book: str = DEFAULT_BOOK,
    known: Mapping[str, Any] | None = None,
    use_pin: bool = True,
    transport: Transport | None = None,
) -> Fetched:
    """Fetch the pricebook that ``origin`` publishes as ``book``, verify it, and return it.

    ``book`` names one of the origin's books (SPEC.md 4.8); the default is ``default``, served
    at ``/.well-known/pricebook.json``. ``known`` is what an earlier call returned as
    ``Fetched.known`` for this origin and book. Pass it
    back to refuse a pricebook older than one already accepted. Without it every pricebook
    looks like the first.

    Raises :class:`~pricebook.errors.PricebookError` with a reason code when the pricebook is
    refused, :class:`FetchError` when it could not be fetched, and
    :class:`~pricebook.errors.ToolError` when ``origin`` is not an origin.
    """
    check_origin(origin)
    path = book_path(book)
    transport = transport or https_transport()
    keys = _get(transport, origin + KEYS_PATH)
    file = _get(transport, origin + path)
    assert keys is not None and file is not None
    pinned = page = None
    if use_pin and book == DEFAULT_BOOK:
        page = _get(transport, origin + PIN_PATH, optional=True)
        if page is not None:
            pinned = parse_pin(page)["digest"]
    result = verify_file(file, keys, pinned, origin, book)
    if result["result"] != "verified":
        raise PricebookError(result["reason"], f"the pricebook from {origin} was refused")
    body = result["pricebook"]
    succession = check_succession(dict(known) if known is not None else None, body)
    return Fetched(
        origin=origin,
        book=book,
        pricebook=body,
        pricebook_digest=result["pricebook_digest"],
        key_id=result["key_id"],
        succession=succession,
        pinned=pinned is not None,
        file=file,
        keys=keys,
        page=page if pinned is not None else None,
    )


def fetch_quote(
    origin: str,
    lines: Lines,
    *,
    mode: str = "final",
    claims: Mapping[str, str] | None = None,
    prior: Mapping[str, int | str] | None = None,
    evaluated_at: int | str | None = None,
    nonce: str | None = None,
    book: str = DEFAULT_BOOK,
    known: Mapping[str, Any] | None = None,
    use_pin: bool = True,
    transport: Transport | None = None,
) -> Quote:
    """Fetch and verify a seller's pricebook, then price ``lines`` against it.

    A refusal to price (an expired pricebook, a quantity past the last band) is not an
    exception: it is a receipt with ``outcome`` ``rejected``, and ``Quote.ok`` is false. Check
    ``ok`` before using ``total``.
    """
    fetched = fetch_pricebook(origin, book=book, known=known, use_pin=use_pin, transport=transport)
    request = build_request(fetched.pricebook, lines, mode=mode, claims=claims, prior=prior, evaluated_at=evaluated_at, nonce=nonce)
    return Quote(fetched=fetched, request=request, receipt=evaluate(fetched.pricebook, request))
