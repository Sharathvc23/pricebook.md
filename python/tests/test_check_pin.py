"""`check` on a saved folder ties the pricebook to the seller's PRICEBOOK.md (SPEC.md 2.1).

Without the pin, a recomputation proves only that the receipt follows from *some* signed
pricebook. The PRICEBOOK.md the seller published says which one, so `quote --save` keeps it
and `check` reads it from the folder. An explicit --pin or --digest replaces it.
"""

import json

from test_cli_flows import ORIGIN, quote, seller  # noqa: F401 - seller is a fixture

from pricebook import digest, strict_parse
from pricebook.cli import main

NOW = "2027-01-05T10:00:00Z"
LATER = "2027-01-05T10:05:00Z"


def check(folder, *args):
    return main(["check", str(folder), "--origin", ORIGIN, "--now", LATER, *args])


def tamper(page):
    text = page.read_text()
    start = text.index('pricebook_digest: "sha256:') + len('pricebook_digest: "sha256:')
    page.write_text(text[:start] + ("0" if text[start] != "0" else "1") + text[start + 1:])


def test_a_changed_fingerprint_in_the_folder_fails_the_check(seller, capsys):
    assert quote("api.call=1", "--now", NOW, "--save", "order") == 0
    tamper(seller / "order/PRICEBOOK.md")
    capsys.readouterr()
    assert check(seller / "order") == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["reason"] == "digest_mismatch"
    assert "holds" not in captured.err


def test_save_keeps_the_sellers_page_and_check_uses_it(seller, capsys):
    assert quote("api.call=1", "--now", NOW, "--save", "order") == 0
    assert "and PRICEBOOK.md in order/" in capsys.readouterr().err
    assert (seller / "order/PRICEBOOK.md").read_bytes() == (seller / "site/PRICEBOOK.md").read_bytes()
    assert check(seller / "order") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["pin_checked"] is True
    assert "no PRICEBOOK.md" not in captured.err


def test_a_folder_without_the_page_still_checks_and_says_so(seller, capsys):
    (seller / "site/PRICEBOOK.md").unlink()
    assert quote("api.call=1", "--now", NOW, "--save", "order") == 0
    assert not (seller / "order/PRICEBOOK.md").exists()
    capsys.readouterr()
    assert check(seller / "order") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["pin_checked"] is False
    assert "note: no PRICEBOOK.md or --digest was given" in captured.err


def test_an_explicit_digest_or_pin_replaces_the_folders_page(seller, capsys):
    assert quote("api.call=1", "--now", NOW, "--save", "order") == 0
    tamper(seller / "order/PRICEBOOK.md")
    body = strict_parse((seller / "order/pricebook.json").read_bytes())["pricebook"]
    assert check(seller / "order", "--digest", digest(body)) == 0
    assert check(seller / "order", "--pin", str(seller / "site/PRICEBOOK.md")) == 0
    assert check(seller / "order", "--digest", "sha256:" + "0" * 64) == 1


def test_saving_again_without_a_page_removes_the_stale_one(seller, capsys):
    assert quote("api.call=1", "--now", NOW, "--save", "order") == 0
    tamper(seller / "order/PRICEBOOK.md")
    (seller / "site/PRICEBOOK.md").unlink()
    assert quote("api.call=1", "--now", NOW, "--save", "order") == 0
    assert not (seller / "order/PRICEBOOK.md").exists()
    capsys.readouterr()
    assert check(seller / "order") == 0


def test_a_local_quote_with_pin_saves_that_page(seller, capsys):
    site = seller / "site"
    assert main(["quote", str(site / ".well-known/pricebook.json"), "api.call=1", "--keys", str(site / ".well-known/pricebook-keys.json"),
                 "--pin", str(site / "PRICEBOOK.md"), "--origin", ORIGIN, "--now", NOW, "--save", "local"]) == 0
    assert (seller / "local/PRICEBOOK.md").read_bytes() == (site / "PRICEBOOK.md").read_bytes()
    assert check(seller / "local") == 0
    assert main(["quote", str(site / ".well-known/pricebook.json"), "api.call=1", "--keys", str(site / ".well-known/pricebook-keys.json"),
                 "--origin", ORIGIN, "--now", NOW, "--save", "local"]) == 0
    assert not (seller / "local/PRICEBOOK.md").exists()
