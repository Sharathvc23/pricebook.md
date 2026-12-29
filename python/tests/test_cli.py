"""The command line tool, end to end: keygen, sign, render, verify, quote."""

import json
import shutil

import pytest
from conftest import ROOT

from pricebook import canonicalize, strict_parse
from pricebook.cli import main

EXAMPLE = ROOT / "examples" / "acme"


@pytest.fixture
def published(tmp_path):
    """A freshly signed copy of the example pricebook, with its key set and PRICEBOOK.md."""
    body = strict_parse(EXAMPLE.joinpath("pricebook.json").read_bytes())["pricebook"]
    (tmp_path / "body.json").write_text(json.dumps(body, indent=2))
    assert main(["keygen", "--private", str(tmp_path / "key.json"), "--public", str(tmp_path / "keys.json")]) == 0
    assert main(["sign", str(tmp_path / "body.json"), "--key", str(tmp_path / "key.json"), "--out", str(tmp_path / "pricebook.json")]) == 0
    shutil.copy(EXAMPLE / "request.json", tmp_path / "request.json")
    return tmp_path


def test_keygen_refuses_to_overwrite_a_private_key(published, capsys):
    before = (published / "key.json").read_bytes()
    assert main(["keygen", "--private", str(published / "key.json"), "--public", str(published / "other.json")]) == 2
    assert "error:" in capsys.readouterr().err
    assert (published / "key.json").read_bytes() == before
    assert (published / "key.json").stat().st_mode & 0o077 == 0


def test_keygen_refuses_to_overwrite_a_key_set(published, capsys):
    """A key set can hold keys that quotes still depend on; one new key must not replace them."""
    before = (published / "keys.json").read_bytes()
    assert main(["keygen", "--private", str(published / "new.json"), "--public", str(published / "keys.json")]) == 2
    assert "already exists" in capsys.readouterr().err
    assert (published / "keys.json").read_bytes() == before
    assert not (published / "new.json").exists()


def test_keygen_leaves_no_key_set_without_its_private_key(published):
    assert main(["keygen", "--private", str(published / "key.json"), "--public", str(published / "other.json")]) == 2
    assert not (published / "other.json").exists()


def test_keygen_writes_nothing_when_the_public_path_has_no_folder(tmp_path, capsys):
    assert main(["keygen", "--private", str(tmp_path / "key.json"), "--public", str(tmp_path / "missing" / "keys.json")]) == 2
    assert "no folder for --public" in capsys.readouterr().err
    assert not (tmp_path / "key.json").exists()


def test_render_refuses_a_url_that_cannot_be_pinned(published, capsys):
    for url in ("http://acme.example/.well-known/pricebook.json", 'https://acme.example/"x'):
        assert main(["render", str(published / "pricebook.json"), "--url", url]) == 2
        captured = capsys.readouterr()
        assert captured.out == "" and "cannot go in a PRICEBOOK.md pin" in captured.err


def test_sign_verify_quote(published, capsys):
    capsys.readouterr()
    assert main(["render", str(published / "pricebook.json"), "--url", "https://acme.example/.well-known/pricebook.json"]) == 0
    (published / "PRICEBOOK.md").write_text(capsys.readouterr().out)
    common = ["--keys", str(published / "keys.json"), "--pin", str(published / "PRICEBOOK.md"), "--origin", "https://acme.example"]
    assert main(["verify", str(published / "pricebook.json"), *common]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == "verified"
    assert main(["quote", str(published / "pricebook.json"), str(published / "request.json"), *common]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["total"] == "898"
    assert out.encode() == canonicalize(json.loads(EXAMPLE.joinpath("receipt.json").read_text())) + b"\n"


def test_quote_will_not_run_on_an_unverified_file_unless_told_to(published, capsys):
    assert main(["quote", str(published / "pricebook.json"), str(published / "request.json")]) == 2
    assert "--unverified" in capsys.readouterr().err
    assert main(["quote", str(published / "pricebook.json"), str(published / "request.json"), "--unverified"]) == 0
    assert "NOT checked" in capsys.readouterr().err


def test_tampered_file_fails_verification_and_produces_no_quote(published, capsys):
    path = published / "pricebook.json"
    path.write_bytes(path.read_bytes().replace(b'"amount":"25","description":"Priority', b'"amount":"1","description":"Priority'))
    capsys.readouterr()
    assert main(["quote", str(path), str(published / "request.json"), "--keys", str(published / "keys.json")]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "refused: signature_invalid" in captured.err


def test_wrong_origin_fails(published, capsys):
    capsys.readouterr()
    assert main(["verify", str(published / "pricebook.json"), "--keys", str(published / "keys.json"), "--origin", "https://other.example"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "origin_mismatch"


def test_rejected_quote_exits_nonzero(published, capsys):
    request = json.loads((published / "request.json").read_text())
    request["evaluated_at"] = "2027-02-01T00:00:00Z"
    (published / "request.json").write_text(json.dumps(request))
    capsys.readouterr()
    assert main(["quote", str(published / "pricebook.json"), str(published / "request.json"), "--keys", str(published / "keys.json")]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "expired"


def test_malformed_request_is_a_refusal_not_a_receipt(published, capsys):
    (published / "request.json").write_text('{"spec": "pricebook.md/0.2", "lines": [{"item": "priority.tx", "quantity": 1}]}')
    assert main(["quote", str(published / "pricebook.json"), str(published / "request.json"), "--keys", str(published / "keys.json")]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "request_invalid" in captured.err


def check(published, *extra):
    return main(["check", str(published / "pricebook.json"), str(published / "request.json"), str(published / "receipt.json"), "--keys", str(published / "keys.json"), *extra])


def test_check_recomputes_a_receipt(published, capsys):
    shutil.copy(EXAMPLE / "receipt.json", published / "receipt.json")
    capsys.readouterr()
    # The example claims a discount and has a graduated line, so both stay outstanding (exit 3).
    assert check(published, "--now", "2027-01-05T18:20:00Z") == 3
    out = json.loads(capsys.readouterr().out)
    assert out["result"] == "incomplete" and out["total"] == "898"
    assert [entry["check"] for entry in out["outstanding"]] == ["entitlement_evidence", "prior_usage"]
    assert out["receipt_digest"] == EXAMPLE.joinpath("receipt.digest").read_text().strip()


def test_check_refuses_a_receipt_with_one_amount_changed(published, capsys):
    receipt = json.loads(EXAMPLE.joinpath("receipt.json").read_text())
    receipt["total"] = "1"
    (published / "receipt.json").write_text(json.dumps(receipt))
    capsys.readouterr()
    assert check(published, "--now", "2027-01-05T18:20:00Z") == 1
    assert json.loads(capsys.readouterr().out)["result"] == "failed"


# 3 when live: the example claims a discount and has a graduated line, both still outstanding.
@pytest.mark.parametrize(("now", "code"), [
    ("2027-01-05T18:09:00Z", 3),  # inside the 60 second clock allowance before evaluated_at
    ("2027-01-05T18:08:59Z", 1),  # dated in the future
    ("2027-01-05T18:24:59Z", 3),  # last second of the quote's life
    ("2027-01-05T18:25:00Z", 1),  # expires_at itself is expired
])
def test_check_applies_the_quote_lifetime(published, capsys, now, code):
    shutil.copy(EXAMPLE / "receipt.json", published / "receipt.json")
    assert check(published, "--now", now) == code
