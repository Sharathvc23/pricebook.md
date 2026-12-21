"""Run the pricebook command, or a snippet, with the documentation's sample seller offline.

The pages in docs/ quote against https://pricebook.stellarminds.ai, the sample seller the
website serves from examples/sample-seller/site. Here that origin is answered from those files
through the same fetch code and the same checks; every other https address is refused, so a
test can never reach the network.

    python docs_launcher.py quote https://pricebook.stellarminds.ai api.call=1
    python docs_launcher.py --snippet file.py
"""

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_ORIGIN = "https://pricebook.stellarminds.ai"
SAMPLE_SITE = ROOT / "examples" / "sample-seller" / "site"

sys.path.insert(0, str(ROOT / "python"))

import pricebook.fetch as fetch  # noqa: E402


def offline_transport(*args, **kwargs):
    sample = fetch.directory_transport(SAMPLE_ORIGIN, SAMPLE_SITE)

    def get(url: str) -> tuple[int, bytes]:
        if url.startswith(SAMPLE_ORIGIN + "/"):
            return sample(url)
        raise fetch.FetchError(f"could not reach {url}: the documentation tests are offline")

    return get


fetch.https_transport = offline_transport

if __name__ == "__main__":
    if sys.argv[1:2] == ["--snippet"]:
        sys.argv = sys.argv[2:]
        runpy.run_path(sys.argv[0], run_name="__main__")
    else:
        from pricebook.cli import main

        sys.exit(main(sys.argv[1:]))
