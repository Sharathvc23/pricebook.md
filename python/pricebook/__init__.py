"""pricebook.md reference implementation (spec pricebook.md/0.1)."""

from .canonical import MAX_BYTES, MAX_RECEIPT_BYTES, canonicalize, digest, strict_parse
from .errors import PricebookError, ToolError
from .evaluate import AMOUNT_LIMIT, evaluate, round_half_up
from .keys import key_id, trusted_keys
from .pin import parse_pin
from .prior import check_prior_usage
from .request import build_request
from .succession import check_succession
from .schema import SPEC, validate_file, validate_pricebook, validate_request
from .verify import sign_pricebook, signing_input, verify_file

__version__ = "0.1.0"

__all__ = [
    "AMOUNT_LIMIT",
    "MAX_BYTES",
    "MAX_RECEIPT_BYTES",
    "SPEC",
    "PricebookError",
    "ToolError",
    "build_request",
    "canonicalize",
    "check_prior_usage",
    "check_succession",
    "digest",
    "evaluate",
    "key_id",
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
