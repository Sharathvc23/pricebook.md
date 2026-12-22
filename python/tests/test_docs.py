"""The pages in docs/, run as written, so that they cannot drift from the code.

Each page runs in its own empty folder, top to bottom, the way a reader would follow it:

* `sh` blocks run in one shell session, with the `pricebook` command meaning this checkout.
* A block whose info string has `file=NAME`, such as ```` ```toml file=pricebook.toml ````, is
  written to NAME at that point in the session.
* A `console` block whose lines start with `$ ` is a transcript: each command runs there, and
  the lines after it must appear in what it printed. A `console` block without `$ ` is shown,
  not run (install commands, deploy commands).
* Every line of an `output` block must appear in what the page's commands printed.
* `python`, `js` and `go` blocks run after the shell steps, in the same folder.

In expected output, whitespace runs compare equal and `...` stands for any text. The sample
seller https://www.pricebook.md is answered from examples/sample-seller/site, through
the same fetch code; see docs_launcher.py.

The links between pages, and from pages to files in this repository, are checked too, anchors
included.
"""

import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from conftest import ROOT

DOCS = ROOT / "docs"
LAUNCHER = Path(__file__).with_name("docs_launcher.py")
SAMPLE_ORIGIN = "https://www.pricebook.md"
FENCE = re.compile(r"^```(\S*)[ \t]*(.*?)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
ENTRY = re.compile(r"^- \[([^\]]+)\]\(([^)]+)\): (.+)$", re.MULTILINE)
EOF_MARK = "PRICEBOOK_DOCS_EOF"


def index() -> list[tuple[str, str, str]]:
    """(title, link, description) for every entry of docs/README.md, in order."""
    return ENTRY.findall((DOCS / "README.md").read_text(encoding="utf-8"))


def pages() -> list[str]:
    return sorted(p.name for p in DOCS.glob("*.md") if p.name != "README.md")


def blocks(text: str) -> list[tuple[str, dict[str, str], str]]:
    out = []
    for language, info, body in FENCE.findall(text):
        attrs = dict(part.split("=", 1) for part in info.split() if "=" in part)
        out.append((language, attrs, body))
    return out


def _normal(line: str) -> str:
    return " ".join(line.split())


def _matches(expected: str, printed: list[str]) -> bool:
    pattern = ".*".join(re.escape(_normal(piece)) for piece in _normal(expected).split("..."))
    return any(re.fullmatch(pattern, line) for line in printed)


def _missing(expected_block: str, output: str) -> list[str]:
    printed = [_normal(line) for line in output.splitlines()]
    return [line for line in expected_block.splitlines() if line.strip() and not _matches(line, printed)]


def _environment() -> dict[str, str]:
    return {**os.environ, "PYTHON": sys.executable, "LAUNCHER": str(LAUNCHER), "PYTHONPATH": str(ROOT / "python")}


def run_page(name: str, folder: Path) -> dict:
    """Run one page's shell steps; return its output, its transcripts and its snippets."""
    tools = folder / ".bin"
    tools.mkdir(exist_ok=True)
    command = tools / "pricebook"
    command.write_text('#!/bin/sh\nexec "$PYTHON" "$LAUNCHER" "$@"\n')
    command.chmod(0o755)
    script = ["set -eu", f'export PATH="{tools}:$PATH"']
    transcripts: list[tuple[str, str]] = []
    expected: list[str] = []
    snippets: list[tuple[str, str]] = []
    for language, attrs, body in blocks((DOCS / name).read_text(encoding="utf-8")):
        if "file" in attrs:
            script.append(f"cat > {attrs['file']} <<'{EOF_MARK}'\n{body}{EOF_MARK}")
        elif language == "sh":
            script.append(body)
        elif language == "console" and body.startswith("$ "):
            command, *shown = body.splitlines()
            number = len(transcripts)
            script.append(f"echo '@@begin {number}'; {{ {command[2:]} ; }} 2>&1 || true; echo '@@end {number}'")
            transcripts.append((command, "\n".join(shown)))
        elif language == "output":
            expected.append(body)
        elif language in ("python", "js", "go"):
            snippets.append((language, body))
    done = subprocess.run(["bash", "-c", "\n".join(script)], cwd=folder, env=_environment(), capture_output=True, text=True, timeout=300)
    return {"done": done, "transcripts": transcripts, "expected": expected, "snippets": snippets}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    results = {}
    for name in pages():
        folder = tmp_path_factory.mktemp(name.replace(".", "_"))
        results[name] = (folder, run_page(name, folder))
    return results


def test_every_page_is_in_the_index():
    linked = {link for _, link, _ in index()}
    assert set(pages()) <= linked, set(pages()) - linked
    for _, link, _ in index():
        assert (DOCS / link.split("#")[0]).is_file(), link


@pytest.mark.parametrize("name", pages())
def test_the_shell_steps_run(ran, name):
    _, result = ran[name]
    done = result["done"]
    assert done.returncode == 0, f"{name}\n{done.stdout}\n{done.stderr}"


@pytest.mark.parametrize("name", pages())
def test_the_output_shown_is_what_the_commands_print(ran, name):
    _, result = ran[name]
    output = result["done"].stdout + result["done"].stderr
    for block in result["expected"]:
        assert not _missing(block, output), f"{name}: not printed: {_missing(block, output)}"
    for number, (command, shown) in enumerate(result["transcripts"]):
        part = output.split(f"@@begin {number}\n", 1)[1].split(f"@@end {number}\n", 1)[0]
        assert not _missing(shown, part), f"{name}: {command}\n{part}"


@pytest.mark.parametrize("name", pages())
def test_the_code_snippets_run(ran, name):
    folder, result = ran[name]
    for language, body in result["snippets"]:
        if language == "python":
            path = folder / "snippet.py"
            path.write_text(body)
            done = subprocess.run([sys.executable, str(LAUNCHER), "--snippet", str(path)], cwd=folder, env=_environment(), capture_output=True, text=True, timeout=60)
        elif language == "js":
            done = _run_js(folder, body)
        else:
            done = _run_go(folder, body)
        if done is not None:
            assert done.returncode == 0, f"{name} {language}:\n{body}\n{done.stdout}\n{done.stderr}"


def _run_js(folder: Path, body: str):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    index_uri = (ROOT / "js" / "src" / "index.mjs").as_uri()
    site = ROOT / "examples" / "sample-seller" / "site"
    prelude = textwrap.dedent(f"""
        import {{ directoryFetch as __directoryFetch }} from '{index_uri}';
        const __sample = __directoryFetch('{SAMPLE_ORIGIN}', {str(site)!r});
        globalThis.fetch = async (url) => {{
          if (String(url).startsWith('{SAMPLE_ORIGIN}/')) return __sample(String(url));
          throw new Error(`could not reach ${{url}}: the documentation tests are offline`);
        }};
    """)
    path = folder / "snippet.mjs"
    path.write_text(prelude + body.replace("'pricebook-md'", f"'{index_uri}'"))
    return subprocess.run([node, str(path)], cwd=folder, capture_output=True, text=True, timeout=60)


def _run_go(folder: Path, body: str):
    go = shutil.which("go")
    if go is None:
        pytest.skip("Go is not installed")
    module = folder / "gosnippet"
    module.mkdir(exist_ok=True)
    (module / "go.mod").write_text(
        "module docsnippet\n\ngo 1.24\n\nrequire github.com/Sharathvc23/pricebook.md/go v0.0.0\n\n"
        f"replace github.com/Sharathvc23/pricebook.md/go => {ROOT / 'go'}\n"
    )
    (module / "main.go").write_text(body)
    built = subprocess.run([go, "build", "-o", str(folder / "snippet-bin"), "."], cwd=module, capture_output=True, text=True, timeout=300, env={**os.environ, "GOFLAGS": "-mod=mod"})
    if built.returncode != 0:
        return built
    return subprocess.run([str(folder / "snippet-bin")], cwd=folder, capture_output=True, text=True, timeout=60)


# ---------------------------------------------------------------- links

LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading."""
    text = re.sub(r"[`*_]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", heading).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(path: Path) -> set[str]:
    text = FENCE.sub("", path.read_text(encoding="utf-8"))
    seen: dict[str, int] = {}
    out = set()
    for heading in re.findall(r"^#{1,6} (.+)$", text, re.MULTILINE):
        base = slug(heading)
        count = seen.get(base, 0)
        seen[base] = count + 1
        out.add(base if count == 0 else f"{base}-{count}")
    return out


MARKDOWN = sorted([*DOCS.glob("*.md"), ROOT / "README.md", ROOT / "QUICKSTART.md", *ROOT.glob("*/README.md"), *(ROOT / "examples").glob("*/README.md")])


@pytest.mark.parametrize("path", MARKDOWN, ids=lambda p: str(p.relative_to(ROOT)))
def test_relative_links_resolve(path):
    text = FENCE.sub("", path.read_text(encoding="utf-8"))
    for target in LINK.findall(text):
        if re.match(r"[a-z]+:", target):
            continue
        file, _, anchor = target.partition("#")
        resolved = (path.parent / file).resolve() if file else path
        assert resolved.exists(), f"{path.name}: {target} does not exist"
        assert ROOT in resolved.parents or resolved == ROOT, f"{path.name}: {target} leaves the repository"
        if anchor and resolved.suffix == ".md":
            assert anchor in anchors(resolved), f"{path.name}: {target}: no heading with that anchor"


def test_the_command_line_reference_is_current():
    done = subprocess.run([sys.executable, str(ROOT / "tools" / "cli_reference.py"), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_format_examples_are_one_quote_of_the_sample_seller():
    """formats.md shows the five files of one quote by hand; they must still agree with each other."""
    import json

    from pricebook.evaluate import evaluate

    page = (DOCS / "formats.md").read_text(encoding="utf-8")
    section = lambda name: page.split(f"## {name}", 1)[1].split("```json", 1)[1].split("```", 1)[0]  # noqa: E731
    site = ROOT / "examples" / "sample-seller" / "site"
    body = json.loads((site / ".well-known" / "pricebook.json").read_bytes())["pricebook"]
    request = json.loads(section("request.json"))
    receipt = evaluate(body, request)
    pin = (site / "PRICEBOOK.md").read_text(encoding="utf-8").split("\n---\n", 1)[0]
    assert pin in page, "the pin shown is not the sample seller's"
    assert receipt["pricebook_digest"] in section("request.json")
    shown = section("receipt.json")
    for name in ("pricebook_digest", "request_digest"):
        assert f'"{name}": "{receipt[name][:15]}...",' in shown, name
    for name in ("total", "evaluated_at", "expires_at", "seller_origin"):
        assert f'"{name}": "{receipt[name]}"' in shown, name
    keys = json.loads((site / ".well-known" / "pricebook-keys.json").read_bytes())
    assert keys["keys"][0]["x"] in page
