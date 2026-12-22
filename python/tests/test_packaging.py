"""What the PyPI package relies on: one version, the license, the typed marker, a README that
works on PyPI, where relative links do not resolve."""

import re
import tomllib
from pathlib import Path

import pytest
from conftest import ROOT

import pricebook
from pricebook.cli import main

PYTHON = ROOT / "python"
PROJECT = tomllib.loads((PYTHON / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def test_the_version_is_the_same_in_the_package_and_its_metadata():
    assert PROJECT["version"] == pricebook.__version__


def test_pricebook_version_prints_the_version_and_the_spec(capsys):
    with pytest.raises(SystemExit) as exit_:
        main(["--version"])
    assert exit_.value.code == 0
    assert capsys.readouterr().out == f"pricebook {pricebook.__version__} (spec {pricebook.SPEC})\n"


def test_the_package_ships_the_repository_license():
    assert PROJECT["license"] == "MIT"
    assert (PYTHON / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()


def test_the_package_is_marked_typed():
    # The package imported: in the release workflow, the built wheel.
    assert (Path(pricebook.__file__).parent / "py.typed").exists()
    assert "Typing :: Typed" in PROJECT["classifiers"]


def test_the_classifiers_name_the_python_versions_ci_tests():
    workflows = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    tested = re.search(r'python-version: \[([^\]]*)\]', workflows).group(1)
    versions = re.findall(r'"(3\.\d+)"', tested)
    named = sorted(c.rsplit(" ", 1)[1] for c in PROJECT["classifiers"] if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", c))
    assert versions == named
    assert PROJECT["requires-python"] == f">={versions[0]}"


def test_the_pypi_readme_has_no_relative_links():
    readme = (PYTHON / PROJECT["readme"]).read_text(encoding="utf-8")
    links = re.findall(r"\]\(([^)]+)\)", readme)
    assert links
    assert [link for link in links if not link.startswith("https://")] == []
