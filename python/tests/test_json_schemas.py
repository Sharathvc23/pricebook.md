"""The informative JSON Schemas in ../schemas must never be stricter than the specification,
and must accept everything the reference implementation produces."""

import base64
import json

import pytest
from conftest import ROOT, load_suite

from pricebook import PricebookError, validate_request

jsonschema = pytest.importorskip("jsonschema")
referencing = pytest.importorskip("referencing")


def validator(name):
    schemas = {path.name: json.loads(path.read_text()) for path in (ROOT / "schemas").glob("*.schema.json")}
    registry = referencing.Registry().with_resources(
        (schema["$id"], referencing.Resource.from_contents(schema)) for schema in schemas.values()
    )
    schema = schemas[f"{name}.schema.json"]
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema, registry=registry)


def test_pricebook_schema_accepts_every_valid_body_and_no_schema_is_stricter_than_the_spec():
    check = validator("pricebook")
    caught = 0
    for case in load_suite("schema")["cases"]:
        accepted = check.is_valid(case["pricebook"])
        if case["expect"]["ok"]:
            assert accepted, case["id"]
        elif not accepted:
            caught += 1
    for name, body in load_suite("evaluate")["pricebooks"].items():
        assert check.is_valid(body) is (name not in ("malformed", "future")), name
    assert caught >= 30  # the schema is informative, but it should catch most structural mistakes


def test_file_schema_accepts_signed_files():
    check = validator("pricebook-file")
    verified = [c for c in load_suite("verify")["cases"] if c["expect"]["result"] == "verified"]
    assert len(verified) >= 5
    for case in verified:
        assert check.is_valid(json.loads(base64.b64decode(case["file_b64"]))), case["id"]
    assert check.is_valid(json.loads((ROOT / "examples/acme/pricebook.json").read_text()))


def test_request_and_receipt_schemas_agree_with_the_reference():
    request_check, receipt_check = validator("request"), validator("receipt")
    outcomes = set()
    for case in load_suite("evaluate")["cases"]:
        try:
            validate_request(case["request"])
            valid = True
        except PricebookError:
            valid = False
        if valid and "error" not in case["expect"]:
            assert request_check.is_valid(case["request"]), case["id"]
            receipt = case["expect"]["receipt"]
            assert receipt_check.is_valid(receipt), case["id"]
            outcomes.add(receipt["reason"])
    assert len(outcomes) == 14  # ok and all thirteen rejection reasons appear in the vectors
    assert receipt_check.is_valid(json.loads((ROOT / "examples/acme/receipt.json").read_text()))
    assert not receipt_check.is_valid({"spec": "pricebook.md/0.1", "outcome": "rejected", "reason": "ok"})
