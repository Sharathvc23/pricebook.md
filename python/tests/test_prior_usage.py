"""Checking the prior usage a receipt assumed against the seller's figure (SPEC.md 9.6).

The template's `tokens` item is graduated: the first 1,000,000 at 0.0005 USD a token, the
next at 0.00035. Its prices fall, so overstating prior usage lowers the price; `quote` and
`check --prior` are run here as a buyer and a seller would.
"""

import json

import pytest
from test_cli_flows import ORIGIN, quote, seller  # noqa: F401 - seller is a fixture

from pricebook import ToolError, check_prior_usage, digest, evaluate, strict_parse
from pricebook.cli import main

NOW = "2027-01-05T10:00:00Z"
LATER = "2027-01-05T10:05:00Z"


def check(folder, *args):
    return main(["check", folder, "--origin", ORIGIN, "--now", LATER, *args])


def saved(folder):
    body = strict_parse((folder / "pricebook.json").read_bytes())["pricebook"]
    request = json.loads((folder / "request.json").read_text())
    return body, request, evaluate(body, request)


def test_the_seller_figure_that_was_stated_passes(seller, capsys):
    assert quote("tokens=1500000", "--prior", "tokens=10", "--now", NOW, "--save", "order") == 0
    capsys.readouterr()
    assert check("order", "--prior", "tokens=10") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["result"] == "holds" and out["outstanding"] == []
    assert out["prior_usage"] == [{"item": "tokens", "stated": "10", "recorded": "10", "net": "67500", "net_at_recorded": "67500", "passes": True}]


def test_left_out_when_the_seller_counts_usage_fails(seller, capsys):
    assert quote("tokens=1500000", "--now", NOW, "--save", "order") == 0
    capsys.readouterr()
    assert check("order", "--prior", "tokens=2000000") == 1
    out = json.loads(capsys.readouterr().out)
    assert out["result"] == "failed" and out["recomputes"] and out["live"] and out["failed_step"] == 6
    assert out["problem"] == (
        "prior usage of tokens: the receipt states 0, the seller's figure is 2000000, which prices the line at 52500, not 67500 (SPEC.md 9.6)"
    )


def test_a_different_number_with_the_same_price_passes(seller, capsys):
    assert quote("tokens=1000", "--now", NOW, "--save", "order") == 0
    capsys.readouterr()
    assert check("order", "--prior", "tokens=500000") == 0  # both inside the first band
    (entry,) = json.loads(capsys.readouterr().out)["prior_usage"]
    assert (entry["stated"], entry["recorded"], entry["passes"]) == ("0", "500000", True)


def test_a_price_that_would_rise_fails_too(seller, capsys):
    # Overstating under falling prices: the buyer pays less than it owes, and the check catches it.
    assert quote("tokens=1000", "--prior", "tokens=5000000", "--now", NOW, "--save", "order") == 0
    capsys.readouterr()
    assert check("order", "--prior", "tokens=0") == 1
    (entry,) = json.loads(capsys.readouterr().out)["prior_usage"]
    assert entry["passes"] is False and int(entry["net_at_recorded"]) > int(entry["net"])


def test_a_split_order_fails_once_the_first_half_is_accepted(seller, capsys):
    # Two quotes against the same prior usage of 0 (12, 9.6 "One at a time").
    assert quote("tokens=600000", "--now", NOW, "--save", "first") == 0
    assert quote("tokens=600000", "--now", NOW, "--save", "second") == 0
    capsys.readouterr()
    assert check("first", "--prior", "tokens=0") == 0
    capsys.readouterr()
    assert check("second", "--prior", "tokens=600000") == 1  # the first one's billable quantity now counts
    assert "prices the line at 27000, not 30000" in json.loads(capsys.readouterr().out)["problem"]


def test_unchecked_items_stay_outstanding(seller, capsys):
    assert quote("tokens=1500000", "api.call=10", "--now", NOW, "--save", "order") == 0
    capsys.readouterr()
    assert check("order") == 3
    out = json.loads(capsys.readouterr().out)
    assert out["result"] == "incomplete"
    assert out["outstanding"] == [{"check": "prior_usage", "item": "tokens", "prior_quantity": "0", "stated": False}]
    assert "prior_usage" not in out


def test_prior_for_an_item_that_is_not_graduated_is_refused(seller, capsys):
    assert quote("tokens=1", "api.call=10", "--now", NOW, "--save", "order") == 0
    capsys.readouterr()
    assert check("order", "--prior", "api.call=5") == 2
    assert "`api.call` is not a graduated line of this receipt" in capsys.readouterr().err


def test_a_finite_top_band_can_make_the_seller_figure_refuse(seller):
    body, request, receipt = saved_with_tier(seller)
    (entry,) = check_prior_usage(body, request, receipt, {"trial": 80})
    assert entry["passes"] is False and entry["net_at_recorded"] is None and entry["rejected"] == "quantity_out_of_range"


def saved_with_tier(seller):
    # A free tier of 100 with no band above it; 100 units with nothing stated is quoted at 0.
    assert quote("tokens=1", "--now", NOW, "--save", "order") == 0
    body, request, _ = saved(seller / "order")
    body = json.loads(json.dumps(body))
    body["items"].append({"id": "trial", "unit": "call", "model": "graduated", "per": "1", "bands": [{"up_to": "100", "amount": "0"}]})
    request = dict(request, pricebook_digest=digest(body), lines=[{"item": "trial", "quantity": "100"}])
    receipt = evaluate(body, request)
    assert receipt["outcome"] == "quoted" and receipt["total"] == "0"
    return body, request, receipt


@pytest.mark.parametrize("value", ["-1", "1.5", "", "0x10", "01", 1.5, True])
def test_bad_figures_are_refused(seller, value):
    assert quote("tokens=1", "--now", NOW, "--save", "order") == 0
    body, request, receipt = saved(seller / "order")
    with pytest.raises(ToolError):
        check_prior_usage(body, request, receipt, {"tokens": value})


def test_only_a_quoted_receipt_can_be_checked(seller):
    assert quote("tokens=1", "--now", NOW, "--save", "order") == 0
    body, request, _ = saved(seller / "order")
    rejected = evaluate(body, dict(request, asset="EUR"))
    assert rejected["outcome"] == "rejected"
    with pytest.raises(ToolError, match="only a quoted receipt"):
        check_prior_usage(body, request, rejected, {"tokens": 0})


def test_the_quote_note_fits_where_the_request_came_from(seller, capsys):
    assert quote("tokens=1", "--now", NOW, "--save", "order") == 0
    assert "give it with --prior tokens=N" in capsys.readouterr().err
    assert main(["quote", ORIGIN, "order/request.json", "--from-dir", "site"]) == 0
    err = capsys.readouterr().err
    assert 'add "prior_quantity" to the tokens line of the request' in err and "--prior" not in err


def test_a_figure_too_large_for_a_request_fails_the_receipt(seller):
    # SPEC.md 9.6: prior usage can outgrow the 18 digits a request can state; that fails step 6.
    assert quote("tokens=1", "api.call=1", "--now", NOW, "--save", "order") == 0
    body, request, receipt = saved(seller / "order")
    (entry,) = check_prior_usage(body, request, receipt, {"tokens": 10**18})
    assert entry["passes"] is False and entry["rejected"] == "request_invalid" and entry["recorded"] == "1" + "0" * 18
