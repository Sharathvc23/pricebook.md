#!/usr/bin/env python3
"""Run the pricebook.md conformance vectors against any implementation.

The implementation is reached through an adapter: a program you write that reads one JSON
request per line on standard input and writes one JSON reply per line on standard output.
The protocol is in conformance/README.md. This script needs only Python 3.9 or later and
its standard library; it does not use any pricebook.md implementation.

    python3 conformance/run.py -- ./my-adapter
    python3 conformance/run.py --role evaluator -- node my-adapter.mjs
    python3 conformance/run.py --suite evaluate --case graduated -- ./my-adapter

Exit status: 0 when every case that ran passed (and, with --role, every case the role needs
was supported); 1 when any failed; 2 when the run itself could not happen.
"""

from __future__ import annotations

import argparse
import base64
import fnmatch
import hashlib
import json
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

SPEC = "pricebook.md/0.2"
VECTORS = Path(__file__).resolve().parent.parent / "vectors"
SUITES = ["parse", "schema", "verify", "pin", "succession", "evaluate", "large"]
SECTIONS = {
    "parse": "section 3",
    "schema": "section 4",
    "verify": "sections 5 and 6",
    "pin": "section 2.1",
    "succession": "section 10",
    "evaluate": "sections 7 to 9",
    "large": "section 9.4",
}
ROLES = {  # SPEC.md section 11
    "evaluator": ["parse", "schema", "evaluate", "large"],
    "verifier": ["parse", "schema", "verify", "pin", "succession"],
}
SAFE_INTEGER = 2**53 - 1
MAX_RESTARTS = 20


class RunError(Exception):
    """The run cannot continue: exit status 2."""


class NoReply(Exception):
    """The adapter did not answer one request properly. The case fails; the run goes on."""


# ---------------------------------------------------------------- vectors


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise RunError(f"a vector file repeats the key {next(k for k in keys if keys.count(k) > 1)!r}")
    return dict(pairs)


def _no_float(text: str) -> Any:
    raise RunError(f"a vector file holds the number {text}; values sent to adapters must be integers")


def _safe_int(text: str) -> int:
    value = int(text)
    if abs(value) > SAFE_INTEGER:
        raise RunError(f"a vector file holds the integer {text}, which not every JSON parser can read exactly")
    return value


def load_suite(directory: Path, name: str) -> dict[str, Any]:
    """Read a vector file, refusing anything an adapter's JSON parser might not read exactly.

    The vectors keep every input whose bytes matter in base64. Everything else is plain JSON
    with no fractions, no integers beyond 2^53 - 1 and no repeated keys, so the adapter can
    read requests with whatever JSON parser its language has. This checks that promise.
    """
    path = directory / f"{name}.json"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RunError(f"cannot read {path}: {exc.strerror}") from None
    doc = json.loads(text, object_pairs_hook=_no_duplicates, parse_float=_no_float, parse_int=_safe_int)
    if doc.get("spec") != SPEC:
        raise RunError(f"{path} is for {doc.get('spec')!r}; this runner is for {SPEC}")
    return doc


# ---------------------------------------------------------------- the adapter process


class Adapter:
    """One adapter process, restarted when it dies or stops answering."""

    def __init__(self, command: list[str], timeout: float) -> None:
        self.command = command
        self.timeout = timeout
        self.name = "?"
        self.restarts = 0
        self.proc: Optional[subprocess.Popen[bytes]] = None
        self.replies: queue.Queue[Optional[bytes]] = queue.Queue()
        self.stderr: deque[str] = deque(maxlen=20)

    def start(self) -> None:
        try:
            self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as exc:
            raise RunError(f"cannot start the adapter {self.command[0]!r}: {exc.strerror}") from None
        self.replies = queue.Queue()
        threading.Thread(target=self._read_stdout, args=(self.proc, self.replies), daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(self.proc,), daemon=True).start()
        try:
            hello = self.ask({"op": "hello", "spec": SPEC})
        except NoReply as exc:
            raise RunError(f"the adapter did not answer hello: {exc}") from None
        if hello.get("spec") != SPEC:
            raise RunError(f"the adapter implements {hello.get('spec')!r}; these vectors are for {SPEC}")
        self.name = str(hello.get("name", "unnamed adapter"))

    def _read_stdout(self, proc: subprocess.Popen[bytes], into: queue.Queue[Optional[bytes]]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            into.put(line)
        into.put(None)

    def _read_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            self.stderr.append(line.decode("utf-8", "replace").rstrip())

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            self.proc = None

    def restart(self) -> None:
        self.stop()
        self.restarts += 1
        if self.restarts > MAX_RESTARTS:
            raise RunError(f"the adapter was restarted {MAX_RESTARTS} times; giving up")
        self.start()

    def ask(self, request: dict[str, Any]) -> dict[str, Any]:
        """Send one request and wait for one reply. NoReply leaves the process to be restarted."""
        assert self.proc is not None and self.proc.stdin is not None
        line = json.dumps(request, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"
        try:
            self.proc.stdin.write(line)
            self.proc.stdin.flush()
        except OSError:
            raise NoReply(self._exited()) from None
        try:
            raw = self.replies.get(timeout=self.timeout)
        except queue.Empty:
            raise NoReply(f"no reply within {self.timeout:g} seconds") from None
        if raw is None:
            raise NoReply(self._exited())
        try:
            reply = json.loads(raw)
        except ValueError:
            raise NoReply(f"the reply is not JSON: {_clip(raw.decode('utf-8', 'replace').rstrip())}") from None
        if not isinstance(reply, dict):
            raise NoReply(f"the reply is not a JSON object: {_clip(raw.decode('utf-8', 'replace').rstrip())}")
        return reply

    def _exited(self) -> str:
        assert self.proc is not None
        try:
            code = self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            return "the adapter closed its output"
        time.sleep(0.05)  # let the stderr reader catch up
        tail = "; stderr: " + " | ".join(list(self.stderr)[-3:]) if self.stderr else ""
        return f"the adapter exited with status {code}{tail}"


# ---------------------------------------------------------------- comparing


def _clip(text: str, limit: int = 400) -> str:
    return text if len(text) <= limit else text[:limit] + f"... ({len(text)} characters)"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(value: Any) -> Optional[bytes]:
    if not isinstance(value, str):
        return None
    try:
        return base64.b64decode(value, validate=True)
    except ValueError:
        return None


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _refusal(reply: dict[str, Any]) -> str:
    detail = reply.get("detail")
    return f"refused {reply.get('reason')!r}" + (f" ({_clip(str(detail), 200)})" if detail else "")


def _first_difference(want: Any, got: Any, path: str = "") -> str:
    """Where two JSON values first differ, for a readable failure."""
    if isinstance(want, dict) and isinstance(got, dict):
        for key in sorted(set(want) | set(got)):
            if key not in got:
                return f"{path}.{key} is missing"
            if key not in want:
                return f"{path}.{key} should not be there"
            if want[key] != got[key]:
                return _first_difference(want[key], got[key], f"{path}.{key}")
    if isinstance(want, list) and isinstance(got, list):
        if len(want) != len(got):
            return f"{path} has {len(got)} entries, expected {len(want)}"
        for i, (a, b) in enumerate(zip(want, got)):
            if a != b:
                return _first_difference(a, b, f"{path}[{i}]")
    return f"{path or 'the value'} is {json.dumps(got)}, expected {json.dumps(want)}"


def outcome_check(reply: dict[str, Any], expect_ok: bool, reason: Optional[str]) -> Optional[str]:
    """The part every op shares: did it accept or refuse, and for what reason."""
    ok = reply.get("ok")
    if ok is not True and ok is not False:
        return f"the reply has no boolean ok: {_clip(json.dumps(reply))}"
    if expect_ok and not ok:
        return f"expected acceptance, got {_refusal(reply)}"
    if not expect_ok and ok:
        return f"expected refusal {reason!r}, got acceptance"
    if not expect_ok and reply.get("reason") != reason:
        return f"expected refusal {reason!r}, got {_refusal(reply)}"
    return None


def fields_check(reply: dict[str, Any], want: dict[str, Any]) -> Optional[str]:
    for key, value in want.items():
        if reply.get(key) != value:
            return f"{key} is {json.dumps(reply.get(key))}, expected {json.dumps(value)}"
    return None


def run_case(adapter: Adapter, suite: str, case: dict[str, Any], books: dict[str, Any]) -> tuple[str, str]:
    """Returns (status, message). Status is pass, fail or unsupported."""
    expect = case["expect"]
    checks: list[tuple[dict[str, Any], Any]] = []  # (request, judge(reply) -> problem or None)

    if suite == "parse":
        def judge_parse(reply: dict[str, Any]) -> Optional[str]:
            problem = outcome_check(reply, expect["ok"], expect.get("reason"))
            if problem or not expect["ok"]:
                return problem
            return fields_check(reply, {"canonical_b64": expect["canonical_b64"], "digest": expect["digest"]})
        checks.append(({"op": "parse", "bytes_b64": case["input_b64"], "limit": "document"}, judge_parse))

    elif suite == "schema":
        def judge_schema(reply: dict[str, Any]) -> Optional[str]:
            problem = outcome_check(reply, expect["ok"], expect.get("reason"))
            if problem or not expect["ok"]:
                return problem
            return fields_check(reply, {"pricebook_digest": expect["pricebook_digest"]})
        checks.append(({"op": "validate", "pricebook": case["pricebook"]}, judge_schema))

    elif suite == "verify":
        request: dict[str, Any] = {"op": "verify", "file_b64": case["file_b64"]}
        if "keys_b64" in case:
            request["keys_b64"] = case["keys_b64"]
        else:
            request["keys"] = case["keys"]
        for name in ("pin", "origin", "book"):
            if name in case:
                request[name] = case[name]
        verified = expect["result"] == "verified"

        def judge_verify(reply: dict[str, Any]) -> Optional[str]:
            problem = outcome_check(reply, verified, expect.get("reason"))
            if problem or not verified:
                return problem
            return fields_check(reply, {"pricebook_digest": expect["pricebook_digest"], "key_id": expect["key_id"]})
        checks.append((request, judge_verify))

    elif suite == "pin":
        markdown = case["markdown_b64"] if "markdown_b64" in case else _b64(case["markdown"].encode("utf-8"))

        def judge_pin(reply: dict[str, Any]) -> Optional[str]:
            problem = outcome_check(reply, expect["ok"], expect.get("reason"))
            if problem or not expect["ok"]:
                return problem
            return fields_check(reply, {"url": expect["pin"]["url"], "digest": expect["pin"]["digest"]})
        checks.append(({"op": "pin", "markdown_b64": markdown}, judge_pin))

    elif suite == "succession":
        def judge_succession(reply: dict[str, Any]) -> Optional[str]:
            problem = outcome_check(reply, expect["ok"], expect.get("reason"))
            if problem or not expect["ok"]:
                return problem
            return fields_check(reply, {"result": expect["result"]})
        checks.append(({"op": "succession", "known": case["known"], "candidate": case["candidate"]}, judge_succession))

    elif suite == "evaluate":
        if case["pricebook"] not in books:
            return "fail", f"the vector names an unknown pricebook {case['pricebook']!r}"

        def judge_evaluate(reply: dict[str, Any]) -> Optional[str]:
            if "error" in expect:
                return outcome_check(reply, False, expect["error"])
            problem = outcome_check(reply, True, None)
            if problem:
                return problem
            data = _unb64(reply.get("receipt_b64"))
            if data is None:
                return "receipt_b64 is missing or not base64"
            if _digest(data) == expect["receipt_digest"]:
                return None
            try:
                got = json.loads(data)
            except ValueError:
                return f"the receipt is not JSON: {_clip(data.decode('utf-8', 'replace'))}"
            if got == expect["receipt"]:
                return "the receipt has the right content but is not in canonical form (RFC 8785)"
            return "the receipt differs: " + _first_difference(expect["receipt"], got)
        checks.append(({"op": "evaluate", "pricebook": books[case["pricebook"]], "request": case["request"]}, judge_evaluate))

    elif suite == "large":
        # Three steps: evaluate, read the receipt back under the receipt limit, and confirm the
        # document limit refuses it (SPEC.md 9.4). The second and third requests are built
        # from the first reply, so they are sent one at a time below.
        return _run_large(adapter, case, books)

    for request, judge in checks:
        request = {"id": case["id"], **request}
        reply = adapter.ask(request)
        if reply.get("unsupported") is True:
            return "unsupported", f"the adapter does not support {request['op']}"
        problem = judge(reply)
        if problem:
            return "fail", problem
    return "pass", ""


def _run_large(adapter: Adapter, case: dict[str, Any], books: dict[str, Any]) -> tuple[str, str]:
    expect = case["expect"]
    reply = adapter.ask({"id": case["id"], "op": "evaluate", "pricebook": books[case["pricebook"]], "request": case["request"]})
    if reply.get("unsupported") is True:
        return "unsupported", "the adapter does not support evaluate"
    problem = outcome_check(reply, True, None)
    if problem:
        return "fail", problem
    data = _unb64(reply.get("receipt_b64"))
    if data is None:
        return "fail", "receipt_b64 is missing or not base64"
    if len(data) != expect["receipt_length"] or _digest(data) != expect["receipt_digest"]:
        return "fail", f"the receipt is {len(data):,} bytes with digest {_digest(data)}, expected {expect['receipt_length']:,} bytes with {expect['receipt_digest']}"
    back = adapter.ask({"id": case["id"], "op": "parse", "bytes_b64": _b64(data), "limit": "receipt"})
    if back.get("unsupported") is True:
        return "unsupported", "the adapter does not support parse"
    problem = outcome_check(back, True, None) or fields_check(back, {"digest": expect["receipt_digest"]})
    if problem:
        return "fail", "reading the receipt back under the receipt limit of 9.4: " + problem
    capped = adapter.ask({"id": case["id"], "op": "parse", "bytes_b64": _b64(data), "limit": "document"})
    problem = outcome_check(capped, False, "too_large")
    if problem:
        return "fail", "reading the receipt under the 1 MiB document limit of 3.1: " + problem
    return "pass", ""


# ---------------------------------------------------------------- the run


def run(args: argparse.Namespace) -> dict[str, Any]:
    suites = args.suite or (sorted(set().union(*(ROLES[r] for r in args.role)), key=SUITES.index) if args.role else SUITES)
    docs = {name: load_suite(args.vectors, name) for name in suites}
    adapter = Adapter(args.command, args.timeout)
    adapter.start()
    report: dict[str, Any] = {"adapter": adapter.name, "spec": SPEC, "vectors": str(args.vectors), "suites": {}}
    try:
        for name in suites:
            doc = docs[name]
            results = []
            for case in doc["cases"]:
                if args.case and not any(fnmatch.fnmatchcase(case["id"], p if any(c in p for c in "*?[") else f"*{p}*") for p in args.case):
                    continue
                try:
                    status, message = run_case(adapter, name, case, doc.get("pricebooks", {}))
                except NoReply as exc:
                    status, message = "fail", str(exc)
                    adapter.restart()
                results.append({"id": case["id"], "description": case["description"], "status": status, "message": message})
            report["suites"][name] = results
    finally:
        adapter.stop()
    report["roles"] = {}
    for role, needed in ROLES.items():
        if not set(needed) <= set(suites) or args.case:
            report["roles"][role] = "not run"
            continue
        statuses = [r["status"] for s in needed for r in report["suites"][s]]
        report["roles"][role] = "pass" if all(s == "pass" for s in statuses) else ("fail" if "fail" in statuses else "unsupported")
    report["restarts"] = adapter.restarts
    return report


def print_report(report: dict[str, Any], show: int) -> None:
    out = sys.stdout
    out.write(f"pricebook.md conformance for {report['adapter']} ({report['spec']})\n\n")
    total = passed = 0
    for name, results in report["suites"].items():
        counts = {s: sum(1 for r in results if r["status"] == s) for s in ("pass", "fail", "unsupported")}
        total += len(results)
        passed += counts["pass"]
        extra = "".join(f", {counts[s]} {s.replace('fail', 'failed')}" for s in ("fail", "unsupported") if counts[s])
        out.write(f"  {name + '.json':<17} {counts['pass']:>3}/{len(results):<4} {SECTIONS[name]}{extra}\n")
    failures = [(name, r) for name, results in report["suites"].items() for r in results if r["status"] == "fail"]
    if failures:
        out.write(f"\nFailures ({len(failures)}):\n")
        for name, r in failures[:show]:
            out.write(f"\n  {name}/{r['id']}\n    {r['description']}\n    {r['message']}\n")
        if len(failures) > show:
            out.write(f"\n  ... and {len(failures) - show} more (--show N, or --json for all)\n")
    out.write("\nRoles (SPEC.md section 11):\n")
    for role, verdict in report["roles"].items():
        needed = ", ".join(ROLES[role])
        out.write(f"  {role.capitalize():<10} {verdict:<12} needs {needed}\n")
    out.write(f"\n{passed}/{total} cases passed")
    if report["restarts"]:
        out.write(f"; the adapter was restarted {report['restarts']} time(s)")
    out.write("\n")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="Run the pricebook.md conformance vectors against an adapter (see conformance/README.md).",
        usage="%(prog)s [options] -- COMMAND [ARGS...]",
    )
    parser.add_argument("--vectors", type=Path, default=VECTORS, help="the vectors directory (default: the one next to this script)")
    parser.add_argument("--suite", action="append", choices=SUITES, help="run only this suite (repeatable)")
    parser.add_argument("--role", action="append", choices=sorted(ROLES), help="run the suites a role needs, and fail if any is unsupported (repeatable)")
    parser.add_argument("--case", action="append", metavar="PATTERN", help="run only cases whose id contains PATTERN, or matches it as a glob (repeatable)")
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds to wait for each reply (default 30)")
    parser.add_argument("--show", type=int, default=20, help="how many failures to print (default 20)")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON instead")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="the adapter command, after --")
    args = parser.parse_args(argv)
    if args.command and args.command[0] == "--":
        args.command = args.command[1:]
    if not args.command:
        parser.error("give the adapter command after --, for example: run.py -- python3 my_adapter.py")
    if args.suite and args.role:
        parser.error("give --suite or --role, not both")
    try:
        report = run(args)
    except RunError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        print_report(report, args.show)
    failed = any(r["status"] == "fail" for results in report["suites"].values() for r in results)
    role_short = any(report["roles"][role] in ("fail", "unsupported") for role in args.role or [])
    return 1 if failed or role_short else 0


if __name__ == "__main__":
    sys.exit(main())
