"""One-call buying: build_request, fetch_pricebook and fetch_quote, over fakes and over real TLS."""

import contextlib
import datetime
import functools
import re
import http.server
import shutil
import socket
import ssl
import threading

import pytest
from conftest import ROOT

from pricebook import PricebookError, canonicalize, strict_parse
from pricebook.errors import ToolError
from pricebook.fetch import FetchError, check_origin, directory_transport, fetch_pricebook, fetch_quote, https_transport
from pricebook.request import build_request

EXAMPLE = ROOT / "examples" / "acme"
ORIGIN = "https://acme.example"
FILES = {
    "/.well-known/pricebook.json": (EXAMPLE / "pricebook.json").read_bytes(),
    "/.well-known/pricebook-keys.json": (EXAMPLE / "pricebook-keys.json").read_bytes(),
    "/PRICEBOOK.md": (EXAMPLE / "PRICEBOOK.md").read_bytes(),
}
BODY = strict_parse(FILES["/.well-known/pricebook.json"])["pricebook"]
REQUEST = strict_parse((EXAMPLE / "request.json").read_bytes())
ORDER = {"attest.call": 2500, "sandbox.second": 6000, "priority.tx": 1}


def fake(files=FILES, origin=ORIGIN, **overrides):
    asked = []

    def get(url):
        asked.append(url)
        if url in overrides:
            return overrides[url]
        path = url[len(origin) :] if url.startswith(origin) else None
        return (200, files[path]) if path in files else (404, b"")

    get.asked = asked
    return get


def reason(call):
    with pytest.raises(PricebookError) as caught:
        call()
    return caught.value.reason


# ------------------------------------------------------------------ build_request


def test_build_request_matches_the_example_given_the_same_time_and_nonce():
    claims = {"partner": REQUEST["entitlements"][0]["proof_digest"]}
    request = build_request(BODY, ORDER, claims=claims, evaluated_at=REQUEST["evaluated_at"], nonce=REQUEST["nonce"])
    assert canonicalize(request) == canonicalize(REQUEST)
    assert len(build_request(BODY, {"priority.tx": 1})["nonce"]) == 22


@pytest.mark.parametrize("quantity", [-1, 1.5, "01", "1e3", "١٢", 10**18, None, True])
def test_build_request_refuses_quantities_that_are_not_quantities(quantity):
    with pytest.raises(ToolError):
        build_request(BODY, {"attest.call": quantity})


def test_build_request_suggests_the_item_or_entitlement_you_meant():
    with pytest.raises(ToolError) as caught:
        build_request(BODY, {"attest.cal": 1})
    assert "attest.call" in caught.value.hint
    with pytest.raises(ToolError) as caught:
        build_request(BODY, {"attest.call": 1}, claims={"partnr": "sha256:" + "0" * 64})
    assert "partner" in caught.value.hint
    with pytest.raises(ToolError):
        build_request(BODY, {"attest.call": 1}, prior={"sandbox.second": 3})
    with pytest.raises(ToolError):
        build_request(BODY, {})


# ------------------------------------------------------------------ fetch over a fake transport


def test_fetch_quote_reproduces_the_worked_example_byte_for_byte():
    transport = fake()
    quote = fetch_quote(
        ORIGIN, ORDER, claims={"partner": REQUEST["entitlements"][0]["proof_digest"]},
        evaluated_at=REQUEST["evaluated_at"], nonce=REQUEST["nonce"], transport=transport,
    )
    assert quote.ok and quote.total == "898" and quote.total_text == "8.98 USD"
    assert canonicalize(quote.receipt) == canonicalize(strict_parse((EXAMPLE / "receipt.json").read_bytes()))
    assert quote.receipt_digest == (EXAMPLE / "receipt.digest").read_text().strip()
    assert quote.fetched.pinned and quote.fetched.succession == "first"
    assert transport.asked == [ORIGIN + "/.well-known/pricebook-keys.json", ORIGIN + "/.well-known/pricebook.json", ORIGIN + "/PRICEBOOK.md"]


def test_a_refusal_to_price_is_a_receipt_not_an_exception():
    quote = fetch_quote(ORIGIN, {"priority.tx": 1}, evaluated_at="2027-02-01T00:00:00Z", transport=fake())
    assert not quote.ok and quote.reason == "expired" and quote.total is None and quote.total_text is None


def test_the_pin_url_is_never_fetched():
    page = FILES["/PRICEBOOK.md"].replace(b"https://acme.example/.well-known/pricebook.json", b"https://evil.example/p.json")
    transport = fake({**FILES, "/PRICEBOOK.md": page})
    fetch_pricebook(ORIGIN, transport=transport)
    assert not any("evil" in url for url in transport.asked)


def test_a_missing_pin_is_skipped_and_a_malformed_one_refused():
    without = {path: data for path, data in FILES.items() if path != "/PRICEBOOK.md"}
    assert fetch_pricebook(ORIGIN, transport=fake(without)).pinned is False
    assert reason(lambda: fetch_pricebook(ORIGIN, transport=fake({**FILES, "/PRICEBOOK.md": b"# hello\n"}))) == "pin_invalid"
    assert fetch_pricebook(ORIGIN, use_pin=False, transport=fake({**FILES, "/PRICEBOOK.md": b"# hello\n"})).pinned is False


def test_a_stale_pin_is_refused():
    page = FILES["/PRICEBOOK.md"]
    pinned = re.search(rb"sha256:([0-9a-f])", page)
    assert pinned is not None
    stale = page.replace(pinned.group(0), b"sha256:" + (b"1" if pinned.group(1) == b"0" else b"0"), 1)
    assert reason(lambda: fetch_pricebook(ORIGIN, transport=fake({**FILES, "/PRICEBOOK.md": stale}))) == "digest_mismatch"


def test_files_served_by_another_origin_are_refused():
    other = "https://other.example"
    assert reason(lambda: fetch_pricebook(other, transport=fake(origin=other))) == "origin_mismatch"


def test_a_rollback_is_refused_once_a_newer_pricebook_is_remembered():
    first = fetch_pricebook(ORIGIN, transport=fake())
    assert fetch_pricebook(ORIGIN, known=first.known, transport=fake()).succession == "unchanged"
    assert reason(lambda: fetch_pricebook(ORIGIN, known={"serial": 2, "digest": first.pricebook_digest}, transport=fake())) == "serial_rollback"
    assert reason(lambda: fetch_pricebook(ORIGIN, known={"serial": 1, "digest": "sha256:" + "0" * 64}, transport=fake())) == "serial_conflict"


def test_oversized_files_and_error_statuses():
    keys = ORIGIN + "/.well-known/pricebook-keys.json"
    assert reason(lambda: fetch_pricebook(ORIGIN, transport=fake(**{keys: (200, b" " * (1_048_576 + 1))}))) == "too_large"
    with pytest.raises(FetchError, match="500"):
        fetch_pricebook(ORIGIN, transport=fake(**{keys: (500, b"")}))
    with pytest.raises(FetchError, match="404"):
        fetch_pricebook(ORIGIN, transport=fake({}))


@pytest.mark.parametrize(
    ("origin", "suggestion"),
    [("https://Acme.example/", "https://acme.example"), (" https://acme.example ", "https://acme.example"), ("http://acme.example", None), ("acme.example", None)],
)
def test_bad_origins_are_refused_with_the_fix_when_there_is_one(origin, suggestion):
    with pytest.raises(ToolError) as caught:
        check_origin(origin)
    assert (suggestion in caught.value.hint) if suggestion else ("did you mean" not in caught.value.hint)


def test_directory_transport_serves_a_site_folder(tmp_path):
    for path, data in FILES.items():
        (tmp_path / path.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path.lstrip("/")).write_bytes(data)
    (tmp_path / "secret.txt").write_text("not served")
    transport = directory_transport(ORIGIN, tmp_path)
    assert fetch_pricebook(ORIGIN, transport=transport).pinned
    assert transport(ORIGIN + "/secret.txt") == (404, b"")
    assert transport(ORIGIN + "/.well-known/../secret.txt") == (404, b"")
    with pytest.raises(FetchError):
        transport("https://other.example/.well-known/pricebook.json")


# ------------------------------------------------------------------ over real TLS


@pytest.fixture(scope="module")
def tls_site(tmp_path_factory):
    """An HTTPS server on localhost with its own certificate authority, serving the example."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    folder = tmp_path_factory.mktemp("tls")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    (folder / "cert.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))

    root = folder / "site"
    for path, data in FILES.items():
        (root / path.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
        (root / path.lstrip("/")).write_bytes(data)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect/.well-known/pricebook-keys.json":
                self.send_response(302)
                self.send_header("Location", "/.well-known/pricebook-keys.json")
                self.end_headers()
                return
            super().do_GET()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"port": server.server_address[1], "cafile": str(folder / "cert.pem"), "keyfile": str(folder / "key.pem"), "root": root}
    server.shutdown()
    shutil.rmtree(folder, ignore_errors=True)


def test_over_real_tls_the_seller_origin_is_fetched_and_verified(tls_site):
    origin = f"https://localhost:{tls_site['port']}"
    transport = https_transport(context=ssl.create_default_context(cafile=tls_site["cafile"]))
    # The example names https://acme.example as its seller, so served from here it must be refused.
    assert reason(lambda: fetch_pricebook(origin, transport=transport)) == "origin_mismatch"


def test_over_real_tls_an_unknown_certificate_is_refused(tls_site):
    with pytest.raises(FetchError, match="could not reach"):
        fetch_pricebook(f"https://localhost:{tls_site['port']}", transport=https_transport(timeout=5))


def test_over_real_tls_redirects_are_not_followed(tls_site):
    transport = https_transport(context=ssl.create_default_context(cafile=tls_site["cafile"]))
    with pytest.raises(FetchError, match="redirect"):
        transport(f"https://localhost:{tls_site['port']}/redirect/.well-known/pricebook-keys.json")
    assert transport(f"https://localhost:{tls_site['port']}/nothing-here")[0] == 404


def test_over_real_tls_a_seller_on_localhost_quotes(tls_site, tmp_path):
    """Publish a pricebook whose seller is the test server, then buy from it over the network."""
    from pricebook.cli import main

    origin = f"https://localhost:{tls_site['port']}"
    source = tmp_path / "pricebook.toml"
    assert main(["init", "--seller", origin, "--name", "Local", "--dir", str(tmp_path)]) == 0
    assert main(["build", "--source", str(source), "--key", str(tmp_path / "pricebook.private.json"), "--out", str(tls_site["root"]), "--first"]) == 0
    transport = https_transport(context=ssl.create_default_context(cafile=tls_site["cafile"]))
    quote = fetch_quote(origin, {"api.call": 2500}, transport=transport)
    assert quote.ok and quote.total_text == "12.50 USD" and quote.fetched.pinned


# ------------------------------------------------------------------ a server that misbehaves


@pytest.fixture
def raw_tls(tls_site):
    """Start an HTTPS server that sends exactly the given bytes, and then closes, or drips
    one byte at a time for good. Returns a function from those to its origin."""
    stop, listeners, threads = threading.Event(), [], []
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tls_site["cafile"], tls_site["keyfile"])

    def start(answer, *, drip=False, handshake=True):
        listener = socket.create_server(("127.0.0.1", 0))
        listeners.append(listener)

        def serve():
            connection, _ = listener.accept()
            with contextlib.suppress(OSError):
                if not handshake:
                    stop.wait(10)
                    connection.close()
                    return
                with context.wrap_socket(connection, server_side=True) as secure:
                    secure.recv(65536)
                    secure.sendall(answer)
                    while drip and not stop.wait(0.05):
                        secure.sendall(b" ")

        threads.append(threading.Thread(target=serve, daemon=True))
        threads[-1].start()
        return f"https://localhost:{listener.getsockname()[1]}"

    yield start
    stop.set()
    for thread in threads:
        thread.join(5)
    for listener in listeners:
        listener.close()


def failure(origin, cafile, timeout):
    """What fetching raises, or None if it is still waiting after 5 seconds."""
    caught = []

    def fetch():
        try:
            fetch_pricebook(origin, transport=https_transport(timeout=timeout, context=ssl.create_default_context(cafile=cafile)))
        except Exception as exc:
            caught.append(exc)

    thread = threading.Thread(target=fetch, daemon=True)
    thread.start()
    thread.join(5)
    return caught[0] if caught else None


OK = b"HTTP/1.1 200 OK\r\n"


@pytest.mark.parametrize(
    ("answer", "handshake"),
    [(b"", True), (OK + b"X-Slow: ", True), (OK + b"Content-Length: 1000000\r\n\r\n", True), (OK + b"\r\n", True), (b"", False)],
    ids=["status line", "header", "body", "body to the end", "handshake"],
)
def test_the_timeout_is_for_the_whole_file_not_for_each_byte(raw_tls, tls_site, answer, handshake):
    caught = failure(raw_tls(answer, drip=True, handshake=handshake), tls_site["cafile"], 0.5)
    assert type(caught) is FetchError and "timed out" in str(caught), repr(caught)


@pytest.mark.parametrize(
    "answer",
    [
        b"",
        b"NOT HTTP\x1b[2K\r\n\r\n",
        OK + b"A: " + b"a" * 70_000 + b"\r\n\r\n",
        OK + b"A: a\r\n" * 200 + b"\r\n",
        OK + b"Transfer-Encoding: chunked\r\n\r\nzz\r\nabc",
        OK + b"Transfer-Encoding: chunked\r\n\r\nff\r\nabc",
        OK + b"Content-Length: 100\r\n\r\n{}",
    ],
    ids=["nothing", "not HTTP", "long header", "many headers", "bad chunk", "cut chunk", "cut body"],
)
def test_an_answer_that_breaks_http_is_a_fetch_error(raw_tls, tls_site, answer):
    caught = failure(raw_tls(answer), tls_site["cafile"], 5)
    assert type(caught) is FetchError, repr(caught)
    assert "\x1b" not in str(caught)


@pytest.mark.parametrize("origin", ["https://localhost", "https://127.0.0.1", "https://10.0.0.1:8443"])
def test_an_origin_is_checked_for_its_form_not_for_where_it_leads(origin):
    """Refusing private addresses is the caller's job (docs/security.md)."""
    assert check_origin(origin) == origin
