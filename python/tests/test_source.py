"""pricebook.toml: prices as people write them, compiled exactly to the standard's form."""

import pytest

from pricebook import digest, evaluate
from pricebook.request import build_request
from pricebook.source import SourceError, compile_source, parse_duration, template, warnings

NOW = 1798761600  # 2027-01-01T00:00:00Z

HEAD = 'seller = "https://acme.example"\nasset = "USD"\nscale = 2\nvalid_for = "30d"\nquote_ttl = "15m"\n'


def build(items: str, head: str = HEAD, **kwargs):
    return compile_source(head + items, now=NOW, **kwargs)


def refused(text: str, head: str = HEAD) -> SourceError:
    with pytest.raises(SourceError) as caught:
        compile_source(head + text, now=NOW)
    return caught.value


@pytest.mark.parametrize(
    ("written", "per", "amount"),
    [
        ('"0.005"', "10", "5"),  # half a cent: 5 cents per 10 units
        ('"0.0000025"', "100000", "25"),
        ('"12.50"', "1", "1250"),
        ('"12.5"', "1", "1250"),
        ('"0.10"', "1", "10"),  # trailing zeros do not widen per
        ('"0"', "1", "0"),  # a price of zero is a price
        ("3", "1", "300"),  # a TOML integer
        ("0.005", "10", "5"),  # an unquoted number is read from its text, never as a float
        ("0.1", "1", "10"),
    ],
)
def test_prices_compile_exactly(written, per, amount):
    item = build(f'[[item]]\nid = "a"\nprice = {written}\n')["items"][0]
    assert (item["model"], item["per"], item["amount"]) == ("per_unit", per, amount)


def test_a_price_per_many_units_keeps_its_per():
    item = build('[[item]]\nid = "a"\nper = 1000\nprice = "0.005"\n')["items"][0]
    assert (item["per"], item["amount"]) == ("10000", "5")


def test_a_tier_table_shares_one_per():
    item = build('[[item]]\nid = "t"\ngraduated = [{up_to = 1000, price = "0.01"}, {price = "0.005"}]\n')["items"][0]
    assert item == {"id": "t", "model": "graduated", "per": "10", "bands": [{"up_to": "1000", "amount": "10"}, {"up_to": None, "amount": "5"}]}


def test_compiled_prices_quote_what_was_written():
    body = build('[[item]]\nid = "call"\nprice = "0.005"\n')
    receipt = evaluate(body, build_request(body, {"call": 2500}, evaluated_at=NOW + 60))
    assert receipt["total"] == "1250"  # 2,500 x 0.005 = 12.50


@pytest.mark.parametrize(
    ("written", "message"),
    [
        ('"1e3"', "not an amount"),
        ("1e-3", "not an amount"),
        ('"-1"', "not an amount"),
        ('"1,000"', "not an amount"),
        ('".5"', "not an amount"),
        ('"5."', "not an amount"),
        ("inf", "not an amount"),
        ("nan", "not an amount"),
        ("true", "is a number"),
    ],
)
def test_things_that_are_not_amounts_are_refused(written, message):
    assert message in refused(f'[[item]]\nid = "a"\nprice = {written}\n').message


def test_a_charge_finer_than_the_smallest_unit_is_refused():
    error = refused('[[item]]\nid = "a"\nfee = "0.001"\n')
    assert "3 decimal places" in error.message and "scale" in error.hint
    assert "decimal places" in refused('[[item]]\nid = "a"\nprice = "1"\nminimum_charge = "0.001"\n').message


def test_a_price_too_fine_for_18_digit_per_is_refused():
    finest = build('[[item]]\nid = "a"\nprice = "0.0000000000000000001"\n')["items"][0]  # 19 places: per is 10^17
    assert (finest["per"], finest["amount"]) == ("1" + "0" * 17, "1")
    assert "too fine" in refused('[[item]]\nid = "a"\nprice = "0.00000000000000000001"\n').message


def test_misspelt_members_are_named_with_a_suggestion():
    error = refused('[[item]]\nid = "a"\nprise = "1"\n')
    assert "`prise`" in error.message and "`price`" in error.hint
    assert "`seller`" in refused("", head='sellr = "https://a.example"\n').hint


@pytest.mark.parametrize(
    "pricing",
    ['fee = "1"\nprice = "1"', "", 'fee = "1"\nper = 10', 'price = "1"\nperiod = "P1M"'],
)
def test_an_item_needs_exactly_one_way_to_be_priced(pricing):
    refused(f'[[item]]\nid = "a"\n{pricing}\n')


@pytest.mark.parametrize(
    ("discount", "bps"),
    [('"15%"', 1500), ('"12.5%"', 1250), ('"0.01%"', 1), ('"100%"', 10000)],
)
def test_discounts_are_written_as_percentages(discount, bps):
    body = build(f'[[item]]\nid = "a"\nprice = "1"\n[[entitlement]]\nid = "p"\ndiscount = {discount}\nitems = ["a"]\n')
    assert body["entitlements"][0]["discount_bps"] == bps


@pytest.mark.parametrize("discount", ['"0%"', '"100.01%"', '"15"', '"12.345%"', "15"])
def test_bad_discounts_are_refused(discount):
    refused(f'[[item]]\nid = "a"\nprice = "1"\n[[entitlement]]\nid = "p"\ndiscount = {discount}\nitems = ["a"]\n')


def test_validity_from_build_time_or_stated():
    body = build('[[item]]\nid = "a"\nprice = "1"\n')
    assert (body["valid_from"], body["valid_until"], body["quote_ttl_seconds"]) == ("2027-01-01T00:00:00Z", "2027-01-31T00:00:00Z", 900)
    head = 'seller = "https://acme.example"\nasset = "USD"\nscale = 2\nquote_ttl = 60\nvalid_from = 2027-02-01T00:00:00Z\nvalid_until = 2027-03-01\n'
    body = build('[[item]]\nid = "a"\nprice = "1"\n', head=head)
    assert (body["valid_from"], body["valid_until"]) == ("2027-02-01T00:00:00Z", "2027-03-01T00:00:00Z")


@pytest.mark.parametrize(
    "head",
    [
        HEAD.replace('valid_for = "30d"\n', ""),
        HEAD + 'valid_until = "2027-03-01T00:00:00Z"\n',
        HEAD.replace('"30d"', '"30 days"'),
        HEAD.replace('quote_ttl = "15m"\n', ""),
        HEAD + "valid_from = 2027-02-01T00:00:00\n",  # no zone
        HEAD.replace("scale = 2", "scale = 2.0"),
        HEAD.replace("scale = 2", "scale = 31"),
        HEAD.replace('"https://acme.example"', '"https://acme.example/"'),
        HEAD.replace('"USD"', '"usd"'),
    ],
)
def test_bad_headers_are_refused(head):
    refused('[[item]]\nid = "a"\nprice = "1"\n', head=head)


@pytest.mark.parametrize("moment", ["0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"])
def test_a_time_that_leaves_the_calendar_in_utc_is_refused(moment):
    head = HEAD.replace('valid_for = "30d"\n', f"valid_until = {moment}\n")
    assert "not a time this format accepts" in refused('[[item]]\nid = "a"\nprice = "1"\n', head=head).message


def test_durations():
    assert [parse_duration(text, "x") for text in ("90s", "15m", "12h", "30d", "2w", 7)] == [90, 900, 43200, 2592000, 1209600, 7]
    for bad in ("0s", "1y", "15 m", "-1d", 0, True, "1.5h"):
        with pytest.raises(SourceError):
            parse_duration(bad, "x")


def test_a_replacement_gets_the_next_serial_and_names_its_predecessor():
    first = build('[[item]]\nid = "a"\nprice = "1"\n')
    second = build('[[item]]\nid = "a"\nprice = "2"\n', previous=first)
    assert second["serial"] == 2 and second["previous"] == digest(first)
    other = compile_source(HEAD.replace("acme", "other") + '[[item]]\nid = "a"\nprice = "1"\n', now=NOW)
    with pytest.raises(SourceError, match="belongs to"):
        build('[[item]]\nid = "a"\nprice = "2"\n', previous=other)


def test_extensions_must_be_strict_json():
    body = build('[[item]]\nid = "a"\nprice = "1"\n[extensions]\n"example.org.tier" = "gold"\nn = 3\n')
    assert body["extensions"] == {"example.org.tier": "gold", "n": 3}
    for value in ("1.5", "1979-05-27", str(2**53)):
        refused(f'[[item]]\nid = "a"\nprice = "1"\n[extensions]\nx = {value}\n')


def test_the_init_template_compiles_and_warns_about_its_placeholder():
    body = compile_source(template(), now=NOW)
    assert [item["model"] for item in body["items"]] == ["per_unit", "graduated", "fixed"]
    assert any("placeholder" in warning for warning in warnings({}, body, now=NOW))
    assert warnings({}, compile_source(template("https://acme.example", "Acme"), now=NOW), now=NOW) == []
    with pytest.raises(SourceError):
        template('https://a.example"\nscale = 0 #')


def test_warnings_for_valid_but_unlikely_sources():
    body = build('[[item]]\nid = "a"\nvolume = [{up_to = 100, price = "1"}]\n')
    assert any("last band stops at 100" in warning for warning in warnings({}, body, now=NOW))
    assert any("ended" in warning for warning in warnings({}, body, now=NOW + 40 * 86400))


def test_not_toml_is_refused_with_a_line():
    with pytest.raises(SourceError, match="not valid TOML"):
        compile_source('seller = "https://a.example\n', now=NOW)
