"""pricebook.md reference implementation (spec pricebook.md/0.2)."""

from .canonical import MAX_BYTES, MAX_RECEIPT_BYTES, canonicalize, digest, strict_parse
from .check import CLOCK_ALLOWANCE_SECONDS, check_receipt
from .errors import PricebookError, ToolError
from .evaluate import AMOUNT_LIMIT, evaluate, round_half_up
from .keys import key_id, min_serials, trusted_keys
from .pin import parse_pin
from .prior import check_prior_usage
from .request import build_request
from .schema import SPEC, book_of, has_profile, validate_file, validate_pricebook, validate_request
from .server import MemoryReceiptStore, PricebookArchive, ReceiptStore, SellerAcceptor
from .succession import check_succession
from .verify import sign_pricebook, signing_input, verify_file

__version__ = "0.2.0"

__all__ = [
    "AMOUNT_LIMIT",
    "CLOCK_ALLOWANCE_SECONDS",
    "MAX_BYTES",
    "MAX_RECEIPT_BYTES",
    "SPEC",
    "MemoryReceiptStore",
    "PricebookArchive",
    "PricebookError",
    "ReceiptStore",
    "SellerAcceptor",
    "ToolError",
    "book_of",
    "build_request",
    "canonicalize",
    "check_prior_usage",
    "check_receipt",
    "check_succession",
    "digest",
    "evaluate",
    "has_profile",
    "key_id",
    "min_serials",
    "parse_pin",
    "round_half_up",
    "sign_pricebook",
    "signing_input",
    "strict_parse",
    "trusted_keys",
    "validate_file",
    "validate_pricebook",
    "validate_request",
    "verify_file",
]
