"""Properties the specification promises, checked over seeded random inputs."""

import random
import sys

import pytest
from conftest import ROOT, load_suite

from pricebook import AMOUNT_LIMIT, PricebookError, canonicalize, digest, evaluate, round_half_up, strict_parse
from pricebook.canonical import MAX_BYTES

sys.path.insert(0, str(ROOT / "tools"))
import fuzz_diff  # noqa: E402

BASE = load_suite("evaluate")["pricebooks"]["base"]


def quote(pricebook, item, quantity, mode, prior=None, claims=()):
    line = {"item": item, "quantity": str(quantity)}
    if prior is not None:
        line["prior_quantity"] = str(prior)
    request = {
        "spec": pricebook["spec"],
        "pricebook_digest": digest(pricebook),
        "asset": pricebook["asset"]["code"],
        "evaluated_at": "2026-10-03T12:00:00Z",
        "nonce": "A" * 22,
        "mode": mode,
        "lines": [line],
    }
    if claims:
        request["entitlements"] = [{"id": name, "proof_digest": "sha256:" + "11" * 32} for name in claims]
    return evaluate(pricebook, request)


def test_round_half_up_matches_exact_rational_rounding():
    from fractions import Fraction

    rng = random.Random(7)
    for _ in range(20000):
        n, d = rng.randint(0, 10**40), rng.randint(1, 10**20)
        exact = Fraction(n, d)
        floor = exact.numerator // exact.denominator
        expected = floor + 1 if exact - floor >= Fraction(1, 2) else floor
        assert round_half_up(n, d) == expected


def test_round_half_up_ties_go_up():
    assert [round_half_up(n, 2) for n in (0, 1, 2, 3, 5)] == [0, 1, 1, 2, 3]
    assert round_half_up(49999, 100000) == 0
    assert round_half_up(50000, 100000) == 1


@pytest.mark.parametrize("seed", range(4))
def test_cap_quote_is_never_exceeded_by_a_smaller_quantity(seed):
    """A cap quote for q units bounds the final price of every quantity up to q (same prior usage)."""
    rng = random.Random(seed)
    checked = 0
    while checked < 400:
        pricebook = fuzz_diff.make_pricebook(rng)
        pricebook["valid_until"] = "2026-10-08T00:00:00Z"
        item = rng.choice(pricebook["items"])
        if item["model"] not in ("per_unit", "graduated"):
            continue
        claims = [e["id"] for e in pricebook.get("entitlements", []) if rng.random() < 0.5]
        prior = rng.randint(0, 5000) if item["model"] == "graduated" else None
        high = rng.randint(0, 10**6)
        low = rng.randint(0, high)
        cap = quote(pricebook, item["id"], high, "cap", prior, claims)
        if cap["outcome"] != "quoted":
            continue
        final = quote(pricebook, item["id"], low, "final", prior, claims)
        assert final["outcome"] == "quoted"
        assert int(final["total"]) <= int(cap["total"])
        checked += 1


def test_volume_pricing_is_not_monotonic_which_is_why_cap_refuses_it():
    below = quote(BASE, "bulk.export", 100, "final")
    above = quote(BASE, "bulk.export", 101, "final")
    assert int(above["total"]) < int(below["total"])
    assert quote(BASE, "bulk.export", 101, "cap")["reason"] == "cap_unavailable"


@pytest.mark.parametrize("seed", range(3))
def test_receipts_hold_their_own_arithmetic(seed):
    rng = random.Random(100 + seed)
    quoted = 0
    for case in range(1500):
        pricebook = fuzz_diff.make_pricebook(rng)
        request = fuzz_diff.make_request(rng, pricebook, case)
        receipt = evaluate(pricebook, request)
        assert strict_parse(canonicalize(receipt)) == receipt
        assert receipt["pricebook_digest"] == digest(pricebook)
        assert receipt["request_digest"] == digest(request)
        if receipt["outcome"] != "quoted":
            assert "total" not in receipt and "lines" not in receipt
            continue
        quoted += 1
        assert sum(int(line["net"]) for line in receipt["lines"]) == int(receipt["total"]) <= AMOUNT_LIMIT
        items = {item["id"]: item for item in pricebook["items"]}
        for line in receipt["lines"]:
            gross, discount, net = int(line["gross"]), int(line["discount"]), int(line["net"])
            assert 0 <= discount <= gross and net == gross - discount
            expected = round_half_up(gross * line["discount_bps"], 10000)
            floor = int(items[line["item"]].get("minimum_charge", "0"))
            # SPEC.md 8.4: the discount never takes a line below its minimum charge.
            assert discount == min(expected, gross - floor) and net >= floor
    assert quoted > 300


def test_evaluation_does_not_change_its_inputs():
    import copy

    request = {
        "spec": BASE["spec"],
        "pricebook_digest": digest(BASE),
        "asset": "USD",
        "evaluated_at": "2026-10-03T12:00:00Z",
        "nonce": "A" * 22,
        "mode": "final",
        "lines": [{"item": BASE["items"][0]["id"], "quantity": "5"}],
    }
    before = copy.deepcopy((BASE, request))
    first = evaluate(BASE, request)
    assert (BASE, request) == before
    first["asset"]["scale"] = 99
    assert BASE["asset"]["scale"] != 99
    assert evaluate(BASE, request) != first


def test_discovery_file_size_limit():
    from pricebook import parse_pin

    with pytest.raises(PricebookError) as caught:
        parse_pin(b" " * (MAX_BYTES + 1))
    assert caught.value.reason == "too_large"


def test_curve_checks_agree_with_the_signature_library():
    """Every key the curve check accepts must be one the signature library can use, and the
    check must accept every key the library generates."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from pricebook import curve

    for _ in range(200):
        public = Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        assert curve.usable_public_key(public)
        assert curve.encode(curve.decode(public)) == public
        assert curve.multiply(curve.ORDER, curve.decode(public)) == curve.IDENTITY
    base = curve.decode(bytes.fromhex("58" + "66" * 31))
    assert curve.multiply(curve.ORDER, base) == curve.IDENTITY and curve.multiply(curve.ORDER - 1, base) != curve.IDENTITY


def test_size_limit():
    assert strict_parse(b" " * (MAX_BYTES - 1) + b"1") == 1
    with pytest.raises(PricebookError) as caught:
        strict_parse(b" " * MAX_BYTES + b"1")
    assert caught.value.reason == "too_large"


@pytest.mark.parametrize("seed", range(3))
def test_prior_usage_check_against_an_independent_reckoning(seed):
    """SPEC.md 9.6 over random pricebooks: the stated figure always passes. Any other figure
    passes exactly when pricing that one line alone with it gives the receipt's net, unless the
    figures together make the request unpriceable, which fails every line."""
    from pricebook import check_prior_usage

    rng = random.Random(300 + seed)
    checked = 0
    for case in range(3000):
        pricebook = fuzz_diff.make_pricebook(rng)
        pricebook["profiles"] = ["usage"]  # prior usage is checked only under the usage profile
        request = fuzz_diff.make_request(rng, pricebook, case)
        receipt = evaluate(pricebook, request)
        if receipt["outcome"] != "quoted":
            continue
        graduated = [line for line in receipt["lines"] if line["model"] == "graduated"]
        if not graduated:
            continue
        stated = {line["item"]: line["prior_quantity"] for line in graduated}
        assert all(entry["passes"] for entry in check_prior_usage(pricebook, request, receipt, stated))
        recorded = {line["item"]: rng.choice([0, int(line["prior_quantity"]) + rng.randint(0, 3000), rng.randint(0, 10**7)]) for line in graduated}
        results = check_prior_usage(pricebook, request, receipt, recorded)
        if any("rejected" in entry for entry in results):
            assert all(entry["passes"] is False and entry["net_at_recorded"] is None for entry in results)
            continue
        for entry in results:
            alone = dict(request, lines=[dict(next(x for x in request["lines"] if x["item"] == entry["item"]), prior_quantity=str(recorded[entry["item"]]))])
            alone.pop("entitlements", None)
            claims = request.get("entitlements")
            if claims:
                alone["entitlements"] = claims
            again = evaluate(pricebook, alone)
            net = again["lines"][0]["net"] if again["outcome"] == "quoted" else None
            assert entry["passes"] is (net == entry["net"]), (case, entry, net)
            checked += 1
    assert checked > 200
