"""The conformance runner (conformance/run.py) against good and deliberately broken adapters.

A runner that passes a broken implementation is worse than none, so each way an adapter can
be wrong is tried here and must be reported as a failure, with a message that says what.
"""

import json
import shutil
import subprocess
import sys

import pytest
from conftest import ROOT

RUNNER = ROOT / "conformance" / "run.py"
ADAPTERS = ROOT / "conformance" / "adapters"

BROKEN = '''
import json, os, sys, time, base64
sys.path.insert(0, {adapters!r})
import python_adapter as good

MODE = {mode!r}
for line in sys.stdin:
    req = json.loads(line)
    case = req.get("id", "")
    try:
        reply = good.handle(req)
    except good.PricebookError as exc:
        reply = {{"ok": False, "reason": exc.reason}}
    if MODE == "wrong-reason" and req["op"] == "parse" and reply.get("ok") is False:
        reply["reason"] = "something_else"
    if MODE == "tamper" and case == "graduated-two-bands":
        receipt = json.loads(base64.b64decode(reply["receipt_b64"]))
        receipt["total"] = "1024"
        reply["receipt_b64"] = base64.b64encode(good.canonicalize(receipt)).decode()
    if MODE == "indent" and case == "graduated-two-bands":
        receipt = json.loads(base64.b64decode(reply["receipt_b64"]))
        reply["receipt_b64"] = base64.b64encode(json.dumps(receipt, indent=1).encode()).decode()
    if MODE == "crash" and case == "graduated-two-bands":
        sys.stderr.write("boom\\n"); sys.stderr.flush(); os._exit(3)
    if MODE == "hang" and case == "graduated-two-bands":
        time.sleep(30)
    if MODE == "garbage" and case == "graduated-two-bands":
        sys.stdout.write("not json\\n"); sys.stdout.flush(); continue
    if MODE == "evaluator-only" and req["op"] in ("verify", "pin", "succession"):
        reply = {{"unsupported": True}}
    if MODE == "no-limit" and req["op"] == "parse" and req["limit"] == "document":
        req["limit"] = "receipt"
        try:
            reply = good.handle(req)
        except good.PricebookError as exc:
            reply = {{"ok": False, "reason": exc.reason}}
    if MODE == "old-spec" and req["op"] == "hello":
        reply["spec"] = "pricebook.md/0.0"
    sys.stdout.write(json.dumps(reply) + "\\n"); sys.stdout.flush()
'''


def run(*args, adapter=None):
    command = adapter or [sys.executable, str(ADAPTERS / "python_adapter.py")]
    done = subprocess.run([sys.executable, str(RUNNER), *args, "--", *command], capture_output=True, text=True, timeout=300)
    return done.returncode, done.stdout, done.stderr


def broken(tmp_path, mode):
    path = tmp_path / f"broken_{mode.replace('-', '_')}.py"
    path.write_text(BROKEN.format(adapters=str(ADAPTERS), mode=mode))
    return [sys.executable, str(path)]


def report(*args, adapter=None):
    code, out, err = run("--json", *args, adapter=adapter)
    assert out, err
    return code, json.loads(out)


def failures(rep):
    return {(suite, r["id"]): r["message"] for suite, results in rep["suites"].items() for r in results if r["status"] == "fail"}


# ---- refusals the runner must make ----


def test_wrong_reasons_fail_every_refusal_case(tmp_path):
    code, rep = report("--suite", "parse", adapter=broken(tmp_path, "wrong-reason"))
    refusals = [c for c in json.loads((ROOT / "vectors/parse.json").read_text())["cases"] if not c["expect"]["ok"]]
    assert code == 1 and len(failures(rep)) == len(refusals) > 0
    assert all("got refused 'something_else'" in m for m in failures(rep).values())


def test_a_wrong_receipt_names_the_member(tmp_path):
    code, rep = report("--suite", "evaluate", adapter=broken(tmp_path, "tamper"))
    assert code == 1 and failures(rep) == {("evaluate", "graduated-two-bands"): 'the receipt differs: .total is "1024", expected "1025"'}


def test_a_receipt_not_in_canonical_form_fails(tmp_path):
    code, rep = report("--suite", "evaluate", adapter=broken(tmp_path, "indent"))
    assert code == 1
    assert failures(rep) == {("evaluate", "graduated-two-bands"): "the receipt has the right content but is not in canonical form (RFC 8785)"}


def test_a_crash_fails_one_case_and_the_run_goes_on(tmp_path):
    code, rep = report("--suite", "evaluate", adapter=broken(tmp_path, "crash"))
    message = failures(rep)[("evaluate", "graduated-two-bands")]
    assert code == 1 and len(failures(rep)) == 1 and rep["restarts"] == 1
    assert "exited with status 3" in message and "boom" in message
    assert sum(r["status"] == "pass" for r in rep["suites"]["evaluate"]) == len(rep["suites"]["evaluate"]) - 1


def test_a_hang_times_out(tmp_path):
    code, rep = report("--suite", "evaluate", "--timeout", "2", adapter=broken(tmp_path, "hang"))
    assert code == 1 and failures(rep) == {("evaluate", "graduated-two-bands"): "no reply within 2 seconds"}


def test_a_reply_that_is_not_json_fails(tmp_path):
    code, rep = report("--suite", "evaluate", adapter=broken(tmp_path, "garbage"))
    assert code == 1 and failures(rep) == {("evaluate", "graduated-two-bands"): "the reply is not JSON: not json"}


def test_the_large_receipt_must_be_refused_under_the_document_limit(tmp_path):
    code, rep = report("--suite", "large", adapter=broken(tmp_path, "no-limit"))
    (message,) = failures(rep).values()
    assert code == 1 and "1 MiB document limit" in message and "expected refusal 'too_large'" in message


def test_an_adapter_for_another_version_is_refused(tmp_path):
    code, out, err = run(adapter=broken(tmp_path, "old-spec"))
    assert code == 2 and "pricebook.md/0.0" in err and out == ""


def test_a_missing_adapter_is_refused():
    code, _, err = run(adapter=["/no/such/adapter"])
    assert code == 2 and "cannot start the adapter" in err


def test_vectors_with_a_float_are_refused(tmp_path):
    vectors = tmp_path / "vectors"
    shutil.copytree(ROOT / "vectors", vectors)
    doc = (vectors / "schema.json").read_text().replace('"serial": 1,', '"serial": 1.0,', 1)
    (vectors / "schema.json").write_text(doc)
    code, _, err = run("--vectors", str(vectors), "--suite", "schema")
    assert code == 2 and "1.0" in err


# ---- roles ----


def test_an_evaluator_only_adapter(tmp_path):
    adapter = broken(tmp_path, "evaluator-only")
    code, rep = report(adapter=adapter)
    assert code == 0 and rep["roles"] == {"evaluator": "pass", "verifier": "unsupported"}
    assert run("--role", "verifier", adapter=adapter)[0] == 1
    code, rep = report("--role", "evaluator", adapter=adapter)
    assert code == 0 and set(rep["suites"]) == {"parse", "schema", "evaluate", "large"}


def test_a_filtered_run_claims_no_role():
    code, rep = report("--case", "graduated-prior")
    assert code == 0 and rep["roles"] == {"evaluator": "not run", "verifier": "not run"}
    assert {r["id"] for r in rep["suites"]["evaluate"]} >= {"graduated-prior-left-out-states-zero", "graduated-prior-overstated-lowers-price"}
    assert all(not results for suite, results in rep["suites"].items() if suite != "evaluate")


# ---- the reference adapters pass ----


def test_the_python_adapter_passes_everything():
    code, out, err = run()
    assert code == 0, out + err
    total = sum(len(json.loads(f.read_text())["cases"]) for f in (ROOT / "vectors").glob("*.json") if f.name != "test-keys.json")
    assert f"{total}/{total} cases passed" in out and "Evaluator  pass" in out and "Verifier   pass" in out


def test_the_node_adapter_passes_everything():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    code, out, err = run(adapter=[node, str(ADAPTERS / "node_adapter.mjs")])
    assert code == 0, out + err


def test_the_case_count_matches_the_vectors():
    code, rep = report()
    total = sum(len(json.loads((ROOT / f"vectors/{s}.json").read_text())["cases"]) for s in rep["suites"])
    assert code == 0 and sum(len(r) for r in rep["suites"].values()) == total
