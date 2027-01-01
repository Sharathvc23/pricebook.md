"""Seller-side receipt acceptance, archive lookup, replay protection and usage tracking.

Implements the "Accepting seller" role of SPEC.md section 11 and the acceptance rules of
sections 9.3, 9.6 and 12:

- Holds the seller's current and recently replaced signed pricebooks by digest alongside the
  live key set, so raising ``min_serial`` or removing a key takes effect immediately.
- Verifies incoming receipts (as full receipt bytes/JSON or a ``sha256:...`` receipt digest).
- Refuses replayed receipt digests so the same receipt is never accepted twice.
- Serializes acceptance per buyer and tracks cumulative ``billable_quantity`` across all books
  of the origin on accepted ``final`` receipts (never ``cap`` receipts).
"""

from __future__ import annotations

import datetime as _dt
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Protocol, TypeVar

from .canonical import digest, strict_parse
from .check import CLOCK_ALLOWANCE_SECONDS, EntitlementVerifier, check_receipt
from .errors import PricebookError, ToolError
from .fetch import check_origin
from .keys import trusted_keys
from .schema import DEFAULT_BOOK, book_of, format_time, has_profile, parse_time, validate_request
from .verify import verify_file

T = TypeVar("T")


def _default_period(now_ts: int) -> str:
    dt = _dt.datetime.fromtimestamp(now_ts, tz=_dt.timezone.utc)
    return f"{dt.year:04d}-{dt.month:02d}"


def _resolve_now(value: int | str | None) -> int:
    if value is None:
        return int(time.time())
    if isinstance(value, bool):
        raise ToolError("`now` must be an epoch integer or a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return parse_time(value)
        except ValueError as exc:
            raise ToolError(f"`{value}` is not a UTC timestamp", "use YYYY-MM-DDTHH:MM:SSZ") from exc
    raise ToolError("`now` must be an epoch integer or a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)")


class PricebookArchive:
    """In-memory index of a seller's signed pricebook files (current and archived) plus live keys.

    Files are indexed by ``pricebook_digest``. Updating the key set via :meth:`set_keys`
    immediately applies ``min_serial`` withdrawals or key removals to subsequent acceptances.
    """

    def __init__(self, origin: str, keys: bytes | bytearray | Mapping[str, Any], files: Iterable[bytes | bytearray] = ()) -> None:
        check_origin(origin)
        self.origin = origin
        self._lock = threading.RLock()
        self._keys: bytes | dict[str, Any] = b""
        self._entries: dict[str, tuple[bytes, str, dict[str, Any]]] = {}
        self.set_keys(keys)
        for data in files:
            self.add_file(data)

    def set_keys(self, keys: bytes | bytearray | Mapping[str, Any]) -> None:
        """Replace the active JWK Set (bytes or parsed mapping). Validates it immediately."""
        parsed = strict_parse(bytes(keys)) if isinstance(keys, (bytes, bytearray)) else dict(keys)
        trusted_keys(parsed)
        stored: bytes | dict[str, Any] = bytes(keys) if isinstance(keys, (bytes, bytearray)) else parsed
        with self._lock:
            self._keys = stored

    def current_keys(self) -> bytes | dict[str, Any]:
        with self._lock:
            return self._keys

    def add_file(self, data: bytes | bytearray, *, verify: bool = True) -> str:
        """Add a signed pricebook file to the archive and return its ``pricebook_digest``.

        When ``verify`` is true (default), the file must verify against the current key set and
        ``origin`` (allowing ``serial_revoked`` only if ``verify=False``).
        """
        raw = bytes(data)
        with self._lock:
            keys = self._keys
        if verify:
            checked = verify_file(raw, keys, origin=self.origin)
            if checked["result"] != "verified":
                raise PricebookError(checked["reason"], f"pricebook file for {self.origin} was refused")
            body = checked["pricebook"]
            pb_digest = checked["pricebook_digest"]
        else:
            doc = strict_parse(raw)
            if not isinstance(doc, dict) or not isinstance(doc.get("pricebook"), dict):
                raise PricebookError("schema_invalid", "file is not a signed pricebook")
            body = doc["pricebook"]
            if body.get("seller", {}).get("origin") != self.origin:
                raise PricebookError("origin_mismatch")
            pb_digest = digest(body)
        book = book_of(body)
        with self._lock:
            self._entries[pb_digest] = (raw, book, body)
        return pb_digest

    def get(self, pricebook_digest: str) -> tuple[bytes, str, dict[str, Any]] | None:
        with self._lock:
            return self._entries.get(pricebook_digest)

    def digests(self) -> list[str]:
        with self._lock:
            return list(self._entries)

    @classmethod
    def from_directory(
        cls,
        origin: str,
        site_dir: str | Path,
        *,
        archive_dir: str | Path | None = None,
        verify: bool = True,
    ) -> PricebookArchive:
        """Load keys and books from a ``pricebook build`` output directory and optional archive."""
        site = Path(site_dir)
        keys_path = site / ".well-known" / "pricebook-keys.json"
        if not keys_path.is_file():
            raise ToolError(f"cannot find {keys_path}", "point site_dir at the folder written by pricebook build")
        archive = cls(origin, keys_path.read_bytes())
        default_path = site / ".well-known" / "pricebook.json"
        if default_path.is_file():
            archive.add_file(default_path.read_bytes(), verify=verify)
        books_dir = site / ".well-known" / "pricebook"
        if books_dir.is_dir():
            for path in sorted(books_dir.glob("*.json")):
                archive.add_file(path.read_bytes(), verify=verify)
        if archive_dir is not None:
            older = Path(archive_dir)
            if older.is_dir():
                for path in sorted(older.glob("*.json")):
                    archive.add_file(path.read_bytes(), verify=verify)
        return archive


class ReceiptStore(Protocol):
    """Storage contract for replay protection and per-buyer prior usage (SPEC.md 9.6, 12)."""

    def run_for_buyer(self, buyer_id: str | None, fn: Callable[[], T]) -> T:
        """Run ``fn`` serially for ``buyer_id`` so receipts from one buyer are accepted one at a time."""
        ...

    def has_accepted(self, receipt_digest: str) -> bool:
        """Return True if ``receipt_digest`` has already been accepted."""
        ...

    def get_usage(self, buyer_id: str, period: str, items: Iterable[str] | None = None) -> dict[str, int]:
        """Return recorded billable usage per item for ``buyer_id`` in ``period`` (0 if absent)."""
        ...

    def record_acceptance(
        self,
        *,
        receipt_digest: str,
        buyer_id: str | None,
        period: str | None,
        accepted_at: str,
        billable: Mapping[str, int],
    ) -> bool:
        """Atomically record ``receipt_digest`` if not yet accepted and add ``billable`` deltas.

        Returns ``True`` when newly recorded, or ``False`` if ``receipt_digest`` was already
        accepted (without mutating usage).
        """
        ...


class MemoryReceiptStore:
    """Thread-safe in-memory :class:`ReceiptStore` for tests, demos and single-process servers."""

    def __init__(self) -> None:
        self._guard = threading.RLock()
        self._buyer_locks: dict[str, threading.Lock] = {}
        self._accepted: dict[str, dict[str, Any]] = {}
        self._usage: dict[tuple[str, str], dict[str, int]] = {}

    def _lock_for(self, buyer_id: str | None) -> threading.Lock | threading.RLock:
        if buyer_id is None:
            return self._guard
        with self._guard:
            lock = self._buyer_locks.get(buyer_id)
            if lock is None:
                lock = threading.Lock()
                self._buyer_locks[buyer_id] = lock
            return lock

    def run_for_buyer(self, buyer_id: str | None, fn: Callable[[], T]) -> T:
        with self._lock_for(buyer_id):
            return fn()

    def has_accepted(self, receipt_digest: str) -> bool:
        with self._guard:
            return receipt_digest in self._accepted

    def accepted_record(self, receipt_digest: str) -> dict[str, Any] | None:
        with self._guard:
            rec = self._accepted.get(receipt_digest)
            return dict(rec) if rec is not None else None

    def get_usage(self, buyer_id: str, period: str, items: Iterable[str] | None = None) -> dict[str, int]:
        with self._guard:
            bucket = self._usage.get((buyer_id, period), {})
            if items is None:
                return dict(bucket)
            return {item: bucket.get(item, 0) for item in items}

    def record_acceptance(
        self,
        *,
        receipt_digest: str,
        buyer_id: str | None,
        period: str | None,
        accepted_at: str,
        billable: Mapping[str, int],
    ) -> bool:
        with self._guard:
            if receipt_digest in self._accepted:
                return False
            self._accepted[receipt_digest] = {
                "receipt_digest": receipt_digest,
                "buyer_id": buyer_id,
                "period": period,
                "accepted_at": accepted_at,
                "billable": dict(billable),
            }
            if buyer_id is not None and period is not None and billable:
                bucket = self._usage.setdefault((buyer_id, period), {})
                for item, count in billable.items():
                    bucket[item] = bucket.get(item, 0) + int(count)
            return True


class SellerAcceptor:
    """Verify and accept buyer receipts for a seller origin (SPEC.md 9.3, 9.6, 11, 12)."""

    def __init__(
        self,
        archive: PricebookArchive,
        store: ReceiptStore | None = None,
        *,
        verify_entitlement: EntitlementVerifier | None = None,
        clock_allowance: int = CLOCK_ALLOWANCE_SECONDS,
        default_period: Callable[[int], str] = _default_period,
    ) -> None:
        self.archive = archive
        self.store: ReceiptStore = store if store is not None else MemoryReceiptStore()
        self.verify_entitlement = verify_entitlement
        self.clock_allowance = clock_allowance
        self.default_period = default_period

    def prior_usage(
        self,
        buyer_id: str,
        *,
        period: str | None = None,
        items: Iterable[str] | None = None,
        now: int | str | None = None,
    ) -> dict[str, int]:
        """Return ``buyer_id``'s recorded prior usage for ``period`` (SPEC.md 9.6)."""
        active_period = period if period is not None else self.default_period(_resolve_now(now))
        return self.store.get_usage(buyer_id, active_period, items)

    def accept(
        self,
        request: bytes | bytearray | Mapping[str, Any],
        receipt: bytes | bytearray | Mapping[str, Any] | str,
        *,
        buyer_id: str | None = None,
        period: str | None = None,
        now: int | str | None = None,
        verify_entitlement: EntitlementVerifier | None = None,
    ) -> dict[str, Any]:
        """Verify and accept a receipt from a buyer.

        ``request`` is the quote request (bytes or mapping). ``receipt`` is the receipt bytes,
        mapping, or ``sha256:...`` receipt digest string.

        Returns a dict with ``accepted: True`` on success (including ``receipt_digest``,
        ``accepted_at``, ``book``, ``serial``, ``asset``, ``mode``, ``total`` and ``receipt``),
        or ``accepted: False`` with ``reason``, ``problem`` and optional ``failed_step``.
        """
        now_ts = _resolve_now(now)
        active_period = period if period is not None else self.default_period(now_ts)
        ent_checker = verify_entitlement if verify_entitlement is not None else self.verify_entitlement

        try:
            req_obj = strict_parse(bytes(request)) if isinstance(request, (bytes, bytearray)) else dict(request)
            validate_request(req_obj)
        except PricebookError as exc:
            return {"accepted": False, "failed_step": 2, "reason": exc.reason, "problem": str(exc)}

        entry = self.archive.get(req_obj["pricebook_digest"])
        if entry is None:
            return {
                "accepted": False,
                "failed_step": 1,
                "reason": "unknown_pricebook",
                "problem": f"pricebook {req_obj['pricebook_digest']} is not in this seller's archive",
            }
        pb_bytes, pb_book, pb_body = entry

        # SPEC.md 1.3 & 9.6: a usage receipt (usage profile + graduated line) needs buyer_id so
        # prior usage can be checked and receipts from that buyer accepted one at a time.
        graduated_ids = {item["id"] for item in pb_body["items"] if item["model"] == "graduated"}
        needs_usage = has_profile(pb_body, "usage") and any(line["item"] in graduated_ids for line in req_obj["lines"])
        if needs_usage and not buyer_id:
            return {
                "accepted": False,
                "failed_step": 6,
                "reason": "buyer_required",
                "problem": "this receipt has a graduated line under the usage profile and requires buyer_id (SPEC.md 9.6)",
            }

        def _do_accept() -> dict[str, Any]:
            prior_lookup = (
                (lambda items: self.store.get_usage(buyer_id, active_period, items))
                if (needs_usage and buyer_id is not None)
                else None
            )
            checked = check_receipt(
                pb_bytes,
                self.archive.current_keys(),
                req_obj,
                receipt,
                origin=self.archive.origin,
                book=pb_book,
                now=now_ts,
                clock_allowance=self.clock_allowance,
                prior=prior_lookup,
                verify_entitlement=ent_checker,
            )
            if checked["result"] == "failed" and checked.get("failed_step") == 1:
                return {
                    "accepted": False,
                    "failed_step": 1,
                    "reason": checked["reason"],
                    "problem": f"pricebook failed verification: {checked['reason']}",
                    "check": checked,
                }
            if checked["outcome"] != "quoted":
                return {
                    "accepted": False,
                    "failed_step": 3,
                    "reason": "receipt_rejected",
                    "problem": f"only a quoted receipt can be accepted (evaluator returned rejected: {checked['reason']})",
                    "check": checked,
                }
            if not checked["recomputes"]:
                return {
                    "accepted": False,
                    "failed_step": 3,
                    "reason": "step_3_failed",
                    "problem": checked.get("problem", "the receipt is not what this pricebook and request produce"),
                    "check": checked,
                }

            receipt_digest = checked["receipt_digest"]
            if self.store.has_accepted(receipt_digest):
                return {
                    "accepted": False,
                    "reason": "already_accepted",
                    "problem": "this receipt has already been accepted (SPEC.md 12)",
                    "receipt_digest": receipt_digest,
                    "check": checked,
                }

            if checked["result"] == "incomplete":
                return {
                    "accepted": False,
                    "failed_step": 5,
                    "reason": "entitlement_unverified",
                    "problem": "request claims an entitlement, but no verify_entitlement callback was provided (SPEC.md 9.3 step 5)",
                    "check": checked,
                }
            if checked["result"] != "holds":
                return {
                    "accepted": False,
                    "failed_step": checked.get("failed_step"),
                    "reason": f"step_{checked.get('failed_step')}_failed",
                    "problem": checked.get("problem", "receipt failed verification"),
                    "check": checked,
                }

            # SPEC.md 8.3 & 9.6: prior usage counts billable_quantity of final receipts across all
            # books of the origin; fixed items (no billable_quantity) and cap receipts add nothing.
            billable: dict[str, int] = {}
            if checked["mode"] == "final" and buyer_id is not None:
                for line in checked["receipt"]["lines"]:
                    if "billable_quantity" in line:
                        billable[line["item"]] = billable.get(line["item"], 0) + int(line["billable_quantity"])

            accepted_at = format_time(now_ts)
            recorded_new = self.store.record_acceptance(
                receipt_digest=receipt_digest,
                buyer_id=buyer_id,
                period=active_period if buyer_id is not None else None,
                accepted_at=accepted_at,
                billable=billable,
            )
            if not recorded_new:
                return {
                    "accepted": False,
                    "reason": "already_accepted",
                    "problem": "this receipt has already been accepted (SPEC.md 12)",
                    "receipt_digest": receipt_digest,
                    "check": checked,
                }
            return {
                "accepted": True,
                "receipt_digest": receipt_digest,
                "pricebook_digest": checked["pricebook_digest"],
                "request_digest": checked["request_digest"],
                "accepted_at": accepted_at,
                "book": pb_book,
                "serial": checked["serial"],
                "asset": checked["asset"],
                "mode": checked["mode"],
                "total": checked["total"],
                "buyer_id": buyer_id,
                "period": active_period if buyer_id is not None else None,
                "receipt": checked["receipt"],
                "check": checked,
            }

        return self.store.run_for_buyer(buyer_id, _do_accept)


__all__ = [
    "DEFAULT_BOOK",
    "MemoryReceiptStore",
    "PricebookArchive",
    "ReceiptStore",
    "SellerAcceptor",
]
