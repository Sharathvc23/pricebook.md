"""QUICKSTART.md, run as written, so that it cannot drift from the code.

Blocks fenced as `sh` run in order in one shell, in an empty folder, with `pricebook` meaning
this checkout. Then the `python` block runs, and the `js` block if Node.js 20+ is present. The
network is replaced by the `site/` folder the shell steps built, through the same fetch code.
Sample output shown in `shell` blocks is compared with what the commands print.
"""

import os
import re
import shutil
import subprocess
import sys
import textwrap

import pytest
from conftest import ROOT

ORIGIN = "https://acme.example"
TEXT = (ROOT / "QUICKSTART.md").read_text(encoding="utf-8")


def blocks(language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", TEXT, flags=re.MULTILINE | re.DOTALL)


@pytest.fixture(scope="module")
def walked(tmp_path_factory):
    """Run every `sh` block in order; return the folder and the combined output."""
    folder = tmp_path_factory.mktemp("quickstart")
    script = "set -eu\npricebook() { \"$PYTHON\" -m pricebook \"$@\"; }\n" + "\n".join(blocks("sh"))
    env = {**os.environ, "PYTHON": sys.executable, "PYTHONPATH": str(ROOT / "python")}
    done = subprocess.run(["bash", "-c", script], cwd=folder, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    return folder / "acme", done.stdout + done.stderr


def test_the_shell_steps_run(walked):
    site, output = walked
    assert (site / "site/.well-known/pricebook.json").exists()
    assert (site / "order/receipt.json").exists()
    assert '"result":"holds"' in output


def test_the_sample_quote_output_is_what_the_command_prints(walked):
    sample = next(block for block in blocks("shell") if block.startswith("verified "))
    _, output = walked
    printed = {" ".join(line.split()) for line in output.splitlines()}
    for line in sample.splitlines():
        if "..." not in line:
            assert " ".join(line.split()) in printed, line


def test_the_sample_error_is_what_the_command_prints(walked):
    sample = next(block for block in blocks("shell") if "api.cal=1" in block)
    site, _ = walked
    env = {**os.environ, "PYTHONPATH": str(ROOT / "python")}
    done = subprocess.run([sys.executable, "-m", "pricebook", "quote", ORIGIN, "api.cal=1", "--from-dir", "site"], cwd=site, env=env, capture_output=True, text=True)
    assert done.returncode == 2
    for line in sample.splitlines()[1:]:
        assert line in done.stderr


def test_the_python_snippet(walked, monkeypatch, capsys):
    import pricebook.fetch as fetch

    site, _ = walked
    monkeypatch.setattr(fetch, "https_transport", lambda *args, **kwargs: fetch.directory_transport(ORIGIN, site / "site"))
    (snippet,) = blocks("python")
    exec(compile(snippet, "QUICKSTART.md", "exec"), {})
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "12.50 USD" and out[1].startswith("sha256:")


def test_the_javascript_snippet(walked, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int(version.lstrip("v").split(".")[0]) < 20:
        pytest.skip(f"Node.js {version.strip()} is older than 20")
    site, _ = walked
    (snippet,) = blocks("js")
    index = (ROOT / "js" / "src" / "index.mjs").as_uri()
    program = textwrap.dedent(f"""
        import {{ directoryFetch }} from '{index}';
        globalThis.fetch = directoryFetch('{ORIGIN}', {str(site / "site")!r});
    """) + snippet.replace("'pricebook-md'", f"'{index}'")
    path = tmp_path / "snippet.mjs"
    path.write_text(program)
    done = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[0] == "1250"
