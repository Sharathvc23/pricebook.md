"""Books, the usage profile, min_serial and dual signatures (SPEC.md 4.8, 4.9 and 5.3), end to end."""

import json

import pytest
from test_cli_flows import BUILT, ORIGIN, quote, seller  # noqa: F401 - seller is a fixture

from pricebook import PricebookError, ToolError, build_request, strict_parse, verify_file
from pricebook.cli import main
from pricebook.fetch import book_path, directory_transport, fetch_pricebook

NOW = "2027-01-05T10:00:00Z"


def _source(folder, book=None, usage=True):
    text = (folder / "pricebook.toml").read_text()
    if not usage:
        text = text.replace("usage = true ", "# usage = true ")
    if book is not None:
        text = text.replace('# book = "usdc"', f'book = "{book}"')
    (folder / "pricebook.toml").write_text(text)


def _reason(call):
    with pytest.raises(PricebookError) as caught:
        call()
    return caught.value.reason


@pytest.fixture
def two_books(seller):
    """The default book from the seller fixture, and a book `usdc` built into the same site."""
    _source(seller, book="usdc", usage=False)
    assert main(["build", "--now", BUILT]) == 0
    return seller


def test_book_paths():
    assert book_path() == "/.well-known/pricebook.json"
    assert book_path("usdc") == "/.well-known/pricebook/usdc.json"
    for bad in ("USDC", "a/b", "", "-x", "x" * 33):
        with pytest.raises(ToolError):
            book_path(bad)


def test_a_named_book_is_built_beside_the_default_and_leaves_the_pin_alone(two_books):
    site = two_books / "site"
    default = strict_parse((site / ".well-known/pricebook.json").read_bytes())["pricebook"]
    named = strict_parse((site / ".well-known/pricebook/usdc.json").read_bytes())["pricebook"]
    assert "book" not in default and named["book"] == "usdc"
    assert named["serial"] == 1 and "profiles" not in named and default["profiles"] == ["usage"]
    assert f'pricebook_url: "{ORIGIN}/.well-known/pricebook.json"' in (site / "PRICEBOOK.md").read_text()


def test_each_book_is_fetched_from_its_own_path(two_books):
    transport = directory_transport(ORIGIN, two_books / "site")
    assert "book" not in fetch_pricebook(ORIGIN, transport=transport).pricebook
    fetched = fetch_pricebook(ORIGIN, book="usdc", transport=transport)
    assert (fetched.book, fetched.pricebook["book"], fetched.pinned) == ("usdc", "usdc", False)


def test_a_book_served_at_another_books_path_is_refused(two_books):
    site = two_books / "site"
    (site / ".well-known/pricebook/eu.json").write_bytes((site / ".well-known/pricebook.json").read_bytes())
    transport = directory_transport(ORIGIN, site)
    assert _reason(lambda: fetch_pricebook(ORIGIN, book="eu", transport=transport)) == "book_mismatch"
    (site / ".well-known/pricebook.json").write_bytes((site / ".well-known/pricebook/usdc.json").read_bytes())
    # The default path now serves the usdc book. The stale pin would also refuse it; without the pin, the book does.
    assert _reason(lambda: fetch_pricebook(ORIGIN, use_pin=False, transport=transport)) == "book_mismatch"


def test_quote_from_a_named_book(two_books, capsys):
    assert quote("tokens=1500000", "--book", "usdc", "--now", NOW) == 0
    line = json.loads(capsys.readouterr().out)["lines"][0]
    assert "prior_quantity" not in line
    assert quote("tokens=1500000", "--book", "usdc", "--prior", "tokens=10", "--now", NOW) == 2
    assert "does not count usage" in capsys.readouterr().err


def test_prior_usage_needs_the_usage_profile():
    body = {
        "spec": "pricebook.md/0.2", "seller": {"origin": ORIGIN}, "serial": 1, "valid_from": "2027-01-01T00:00:00Z",
        "valid_until": "2027-02-01T00:00:00Z", "quote_ttl_seconds": 60, "asset": {"code": "USD", "scale": 2},
        "items": [{"id": "t", "model": "graduated", "per": "1", "bands": [{"up_to": None, "amount": "1"}]}],
    }
    with pytest.raises(ToolError):
        build_request(body, {"t": 5}, prior={"t": 1})
    assert "prior_quantity" in build_request({**body, "profiles": ["usage"]}, {"t": 5}, prior={"t": 1})["lines"][0]


def test_min_serial_withdraws_a_book_and_only_that_book(two_books):
    site = two_books / "site"
    keys = json.loads((site / ".well-known/pricebook-keys.json").read_text())
    keys["min_serial"] = {"default": 2}
    (site / ".well-known/pricebook-keys.json").write_text(json.dumps(keys))
    transport = directory_transport(ORIGIN, site)
    assert _reason(lambda: fetch_pricebook(ORIGIN, transport=transport)) == "serial_revoked"
    assert fetch_pricebook(ORIGIN, book="usdc", transport=transport).pricebook["serial"] == 1
    keys["min_serial"] = {"default": 0}
    (site / ".well-known/pricebook-keys.json").write_text(json.dumps(keys))
    assert _reason(lambda: fetch_pricebook(ORIGIN, book="usdc", transport=transport)) == "keys_invalid"


def test_a_rotation_build_is_signed_by_both_keys(seller):
    (seller / "pricebook.private.json").rename(seller / "old.private.json")
    assert main(["keygen", "--private", "pricebook.private.json", "--public", "new-key.json"]) == 0
    assert main(["build", "--now", BUILT, "--also-key", "old.private.json"]) == 0
    site = seller / "site/.well-known"
    signed = (site / "pricebook.json").read_bytes()
    assert len(strict_parse(signed)["signatures"]) == 2
    old, new = (json.loads((seller / name).read_text()) for name in ("old.private.json", "pricebook.private.json"))
    for alone in (old, new):
        key_set = {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": alone["x"]}]}
        assert verify_file(signed, key_set, origin=ORIGIN)["result"] == "verified"
    assert len(json.loads((site / "pricebook-keys.json").read_text())["keys"]) == 2
