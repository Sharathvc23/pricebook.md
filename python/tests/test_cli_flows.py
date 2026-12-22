"""The seller and buyer flows of the command line tool, as a newcomer would run them."""

import json
import os

import pytest

from pricebook import canonicalize, digest, evaluate, sign_pricebook, strict_parse
from pricebook.cli import main
from pricebook.keys import b64url_encode
from pricebook.request import build_request

ORIGIN = "https://acme.example"
BUILT = "2027-01-04T00:00:00Z"


@pytest.fixture
def seller(tmp_path, monkeypatch):
    """A folder where `pricebook init` and `pricebook build` have run."""
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--seller", ORIGIN, "--name", "Acme"]) == 0
    assert main(["build", "--now", BUILT]) == 0
    return tmp_path


def quote(*args):
    return main(["quote", ORIGIN, *args, "--from-dir", "site"])


def test_init_writes_a_source_and_a_private_key_that_git_ignores(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".gitignore").write_text("node_modules/")
    assert main(["init"]) == 0
    assert (tmp_path / "pricebook.private.json").stat().st_mode & 0o077 == 0
    assert (tmp_path / ".gitignore").read_text() == "node_modules/\npricebook.private.json\n"
    assert main(["init"]) == 2  # never overwrites
    assert "already exists" in capsys.readouterr().err


def test_build_writes_the_three_files_and_they_verify(seller, capsys):
    site = seller / "site"
    assert main(["verify", str(site / ".well-known/pricebook.json"), "--keys", str(site / ".well-known/pricebook-keys.json"),
                 "--pin", str(site / "PRICEBOOK.md"), "--origin", ORIGIN]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["result"] == "verified" and result["serial"] == 1 and result["asset"] == {"code": "USD", "scale": 2}


def test_build_warns_about_the_placeholder_seller(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    capsys.readouterr()
    assert main(["build", "--now", BUILT]) == 0
    assert "placeholder" in capsys.readouterr().err


def test_rebuilding_advances_the_serial_and_keeps_the_key_set(seller, capsys):
    keys = seller / "site/.well-known/pricebook-keys.json"
    first = strict_parse((seller / "site/.well-known/pricebook.json").read_bytes())["pricebook"]
    extra = {"kty": "OKP", "crv": "Ed25519", "x": json.loads(keys.read_text())["keys"][0]["x"]}
    other = {"kty": "RSA", "n": "AQAB", "e": "AQAB"}
    keys.write_text(json.dumps({"keys": [extra, other]}))
    assert main(["build", "--now", "2027-01-10T00:00:00Z"]) == 0
    second = strict_parse((seller / "site/.well-known/pricebook.json").read_bytes())["pricebook"]
    assert second["serial"] == 2 and second["previous"] == digest(first)
    assert json.loads(keys.read_text())["keys"] == [extra, other]  # nothing dropped, nothing added twice
    assert main(["build", "--now", "2027-01-11T00:00:00Z", "--first"]) == 0
    assert strict_parse((seller / "site/.well-known/pricebook.json").read_bytes())["pricebook"]["serial"] == 1


def test_quote_from_an_origin_prints_a_receipt_and_explains_it(seller, capsys):
    capsys.readouterr()
    assert quote("api.call=2500", "--now", "2027-01-05T10:00:00Z") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["total"] == "1250"
    assert "verified https://acme.example: serial 1 (first), matches its PRICEBOOK.md" in captured.err
    assert quote("api.call=2500", "support.priority=1", "--now", "2027-01-05T10:00:00Z", "--explain") == 0
    out = capsys.readouterr().out
    assert "0.005 USD/call" in out and "fee, monthly" in out and "37.50 USD" in out


def test_quote_mistakes_get_hints(seller, capsys):
    capsys.readouterr()
    assert quote("api.cal=1") == 2
    assert "did you mean `api.call`" in capsys.readouterr().err
    assert quote() == 2
    assert "this pricebook has: api.call, tokens, support.priority" in capsys.readouterr().err
    assert quote("api.call") == 2  # a bare word is read as a request file, which does not exist
    assert main(["quote", "https://Acme.example/", "api.call=1"]) == 2
    assert "did you mean https://acme.example" in capsys.readouterr().err


def test_a_rejected_quote_says_which_line_and_what_to_do(seller, capsys):
    capsys.readouterr()
    assert quote("support.priority=2", "--now", "2027-01-05T10:00:00Z") == 1
    err = capsys.readouterr().err
    assert "refused: invalid_quantity (`support.priority` is a fixed fee and was ordered with quantity 2)" in err
    assert "what to do:" in err


def test_state_refuses_a_rollback(seller, capsys):
    old = (seller / "site/.well-known/pricebook.json").read_bytes()
    assert main(["build", "--now", "2027-01-10T00:00:00Z"]) == 0
    assert quote("api.call=1", "--state", "seen.json", "--now", "2027-01-10T01:00:00Z") == 0
    assert json.loads((seller / "seen.json").read_text())[ORIGIN]["serial"] == 2
    (seller / "site/.well-known/pricebook.json").write_bytes(old)
    (seller / "site/PRICEBOOK.md").unlink()
    capsys.readouterr()
    assert quote("api.call=1", "--state", "seen.json", "--now", "2027-01-10T01:00:00Z") == 1
    assert "refused: serial_rollback" in capsys.readouterr().err
    assert json.loads((seller / "seen.json").read_text())[ORIGIN]["serial"] == 2


def test_save_then_check_the_folder(seller, capsys):
    claim = "partner=sha256:" + "1" * 64
    assert quote("tokens=1500000", "--prior", "tokens=10", "--claim", claim, "--now", "2027-01-05T10:00:00Z", "--save", "order") == 0
    capsys.readouterr()
    # Evidence and prior usage are still to check, so it is incomplete, not holds (exit 3).
    assert main(["check", "order", "--origin", ORIGIN, "--now", "2027-01-05T10:05:00Z"]) == 3
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert out["result"] == "incomplete" and out["recomputes"] and out["live"] and out["mode"] == "final"
    assert "failed_step" not in out and "incomplete: 573.75 USD, final" in captured.err
    assert out["asset"] == {"code": "USD", "scale": 2}
    assert out["outstanding"] == [
        {"check": "entitlement_evidence", "entitlement": "partner", "proof_digest": "sha256:" + "1" * 64},
        {"check": "prior_usage", "item": "tokens", "prior_quantity": "10", "stated": True},
    ]


def test_prior_usage_left_out_is_still_outstanding(seller, capsys):
    # SPEC.md 9.6: a graduated line that leaves prior_quantity out states 0, and that is checked too.
    assert quote("tokens=1500000", "api.call=1", "--now", "2027-01-05T10:00:00Z", "--save", "order") == 0
    err = capsys.readouterr().err
    assert "note: tokens is priced by band and no prior usage was given" in err and "--prior tokens=N" in err
    assert "api.call is priced by band" not in err
    assert main(["check", "order", "--origin", ORIGIN, "--now", "2027-01-05T10:05:00Z"]) == 3
    out = json.loads(capsys.readouterr().out)
    assert out["result"] == "incomplete"
    assert out["outstanding"] == [{"check": "prior_usage", "item": "tokens", "prior_quantity": "0", "stated": False}]


def test_no_prior_usage_note_when_it_was_given(seller, capsys):
    assert quote("tokens=1500000", "--prior", "tokens=0", "--now", "2027-01-05T10:00:00Z") == 0
    assert "no prior usage was given" not in capsys.readouterr().err


def test_check_separates_recomputing_from_being_live(seller, capsys):
    assert quote("api.call=1", "--now", "2027-01-05T10:00:00Z", "--cap", "--save", "order") == 0
    capsys.readouterr()
    assert main(["check", "order", "--origin", ORIGIN, "--now", "2027-01-06T00:00:00Z"]) == 1
    late = json.loads(capsys.readouterr().out)
    assert (late["result"], late["recomputes"], late["live"], late["mode"]) == ("failed", True, False, "cap")
    assert late["failed_step"] == 4
    assert main(["check", "order", "--origin", ORIGIN, "--historical"]) == 0
    historical = json.loads(capsys.readouterr().out)
    assert (historical["result"], historical["live"]) == ("holds", None) and "checked_at" not in historical
    receipt = json.loads((seller / "order/receipt.json").read_text())
    assert receipt["total"] == "1"  # 0.005 rounds half up to one cent
    receipt["total"] = "0"
    (seller / "order/receipt.json").write_text(json.dumps(receipt))
    assert main(["check", "order", "--origin", ORIGIN, "--historical"]) == 1
    tampered = json.loads(capsys.readouterr().out)
    assert tampered["recomputes"] is False and tampered["failed_step"] == 3
    (seller / "order/receipt.json").write_text("{not json")
    assert main(["check", "order", "--origin", ORIGIN, "--historical"]) == 1


def test_check_does_not_crash_on_a_quote_that_expires_in_year_9999(tmp_path, capsys):
    body = {
        "spec": "pricebook.md/0.2", "seller": {"origin": ORIGIN}, "serial": 1,
        "valid_from": "9998-12-01T00:00:00Z", "valid_until": "9998-12-31T23:59:59Z", "quote_ttl_seconds": 2592000,
        "asset": {"code": "USD", "scale": 2}, "items": [{"id": "a", "model": "fixed", "amount": "1"}],
    }
    folder = _bundle(tmp_path, body, {"a": 1}, "9998-12-31T23:59:58Z")
    assert json.loads((folder / "receipt.json").read_text())["expires_at"].startswith("9999-")
    assert main(["check", str(folder), "--origin", ORIGIN, "--now", "9998-12-31T23:59:59Z"]) == 0
    assert json.loads(capsys.readouterr().out)["live"] is True


def test_check_accepts_a_receipt_larger_than_the_reading_limit(tmp_path, capsys):
    """A pricebook under 1 MiB can price a receipt over it; checking compares bytes before parsing."""
    step = 10**15
    bands = [{"up_to": str(step * (i + 1)), "amount": "9" * 27} for i in range(63)] + [{"up_to": None, "amount": "9" * 27}]
    items = [{"id": "x" * 60 + f"{n:04d}", "model": "graduated", "per": "9" * 18, "bands": bands} for n in range(215)]
    body = {
        "spec": "pricebook.md/0.2", "seller": {"origin": ORIGIN}, "serial": 1, "valid_from": "2027-01-01T00:00:00Z",
        "valid_until": "2027-02-01T00:00:00Z", "quote_ttl_seconds": 60, "asset": {"code": "USD", "scale": 2}, "items": items,
    }
    folder = _bundle(tmp_path, body, {item["id"]: 65 * step - 1 for item in items}, "2027-01-02T00:00:00Z")
    assert (folder / "pricebook.json").stat().st_size <= 1_048_576 < (folder / "receipt.json").stat().st_size
    # Recomputes, and holds: without the usage profile no graduated line assumes prior usage.
    assert main(["check", str(folder), "--origin", ORIGIN, "--historical"]) == 0


def _bundle(folder, body, order, evaluated_at):
    seed = os.urandom(32)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    public = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    (folder / "pricebook.json").write_bytes(sign_pricebook(body, seed))
    (folder / "pricebook-keys.json").write_text(json.dumps({"keys": [{"kty": "OKP", "crv": "Ed25519", "x": b64url_encode(public)}]}))
    request = build_request(body, order, evaluated_at=evaluated_at)
    (folder / "request.json").write_bytes(canonicalize(request))
    (folder / "receipt.json").write_bytes(canonicalize(evaluate(body, request)))
    return folder


def test_lint_says_what_to_fix(seller, capsys):
    (seller / "bad.toml").write_text('seller = "https://acme.example"\nasset = "USD"\nscale = 2\nvalid_for = "1d"\nquote_ttl = "1m"\n[[item]]\nid = "a"\nprise = "1"\n')
    (seller / "pretty.json").write_text(json.dumps(json.loads((seller / "site/.well-known/pricebook.json").read_text()), indent=2))
    capsys.readouterr()
    assert main(["lint", "--now", BUILT]) == 0
    assert main(["lint", "bad.toml", "pretty.json", "--now", BUILT]) == 1
    out = capsys.readouterr().out
    assert "did you mean `price`?" in out
    assert "error: non_canonical" in out and "Pretty-printing" in out
    site = "site/.well-known/"
    assert main(["lint", site + "pricebook.json", "--keys", site + "pricebook-keys.json", "--origin", "https://other.example"]) == 1
    assert "origin_mismatch" in capsys.readouterr().out


def test_explain(capsys):
    assert main(["explain", "cap_unavailable"]) == 0
    assert "volume" in capsys.readouterr().out
    assert main(["explain", "digest_mismach"]) == 2
    assert "did you mean `digest_mismatch`" in capsys.readouterr().err
    assert main(["explain"]) == 0
    assert capsys.readouterr().out.count("\n") == 38
