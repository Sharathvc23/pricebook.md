import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_suite(name: str) -> dict:
    return json.loads((ROOT / "vectors" / f"{name}.json").read_text(encoding="utf-8"))


def cases(name: str) -> list:
    return [pytest.param(case, id=case["id"]) for case in load_suite(name)["cases"]]
