"""skills/portolan-bootstrap/scripts/probe-upstream.sh against a local server."""

from __future__ import annotations

import http.server
import os
import subprocess
import threading
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "skills/portolan-bootstrap/scripts/probe-upstream.sh"
SIZE = 50_000


class Upstream(http.server.BaseHTTPRequestHandler):
    """The first path segment selects how the server behaves."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    @property
    def kind(self) -> str:
        return self.path.split("/")[1]

    def cors(self):
        if self.kind in ("nocors", "bare"):
            return
        self.send_header("Access-Control-Allow-Origin", "*")
        if self.command == "OPTIONS":
            allowed = "Range"
            if self.kind != "preflight-headers":
                allowed += ", If-Match, If-Modified-Since, If-None-Match, If-Unmodified-Since"
            self.send_header("Access-Control-Allow-Headers", allowed)
        elif self.kind != "noexpose":
            self.send_header("Access-Control-Expose-Headers", "Content-Range, Accept-Ranges, ETag")

    def do_GET(self):
        if self.kind == "missing":
            self.send_error(404)
            return
        if self.kind in ("redirect", "redirect-to-less"):
            self.send_response(302)
            self.send_header("Location", "/good/a.parquet" if self.kind == "redirect" else "/bare/a.parquet")
            # Headers of the redirect say nothing about the file.
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Expose-Headers", "*")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ranged = "Range" in self.headers and self.kind != "norange"
        size = 16_384 if ranged else SIZE
        self.send_response(206 if ranged else 200)
        if ranged:
            self.send_header("Content-Range", f"bytes 0-{size - 1}/{SIZE}")
        if self.kind not in ("norange", "bare"):
            self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size if self.kind != "badhead" or ranged else 7))
        self.cors()
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(b"x" * size)

    do_HEAD = do_GET

    def do_OPTIONS(self):
        self.send_response(403 if self.kind in ("nocors", "bare", "preflight-status") else 200)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture(scope="module")
def base():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def probe(url: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    return subprocess.run(["bash", str(SCRIPT), url], capture_output=True, text=True, env=env, timeout=60)


def results(run: subprocess.CompletedProcess) -> dict[str, str]:
    lines = [line.split() for line in run.stdout.splitlines() if line.startswith(("PASS ", "FAIL "))]
    return {name.rstrip(":"): state for state, name, *_ in lines}


ALL = {"range", "accept-ranges", "head-size", "cors-read", "cors-expose", "cors-preflight"}


def test_every_capability_passes(base):
    run = probe(f"{base}/good/a.parquet")
    assert results(run) == dict.fromkeys(ALL, "PASS")
    assert run.returncode == 0


@pytest.mark.parametrize(
    ("kind", "failed"),
    [
        ("nocors", {"cors-read", "cors-expose", "cors-preflight"}),
        ("norange", {"range", "accept-ranges"}),
        ("noexpose", {"cors-expose"}),
        ("badhead", {"head-size"}),
        ("preflight-headers", {"cors-preflight"}),
        ("preflight-status", {"cors-preflight"}),
        ("redirect-to-less", {"accept-ranges", "cors-read", "cors-expose", "cors-preflight"}),
    ],
)
def test_only_the_missing_capability_fails(base, kind, failed):
    run = probe(f"{base}/{kind}/a.parquet")
    assert {name for name, state in results(run).items() if state == "FAIL"} == failed
    assert set(results(run)) == ALL
    assert run.returncode == 1


def test_the_read_shows_its_cors_header(base):
    assert "access-control-allow-origin: *" in probe(f"{base}/good/a.parquet").stdout.lower()


def test_a_redirect_is_followed(base):
    run = probe(f"{base}/redirect/a.parquet")
    assert run.returncode == 0
    assert f"{base}/good/a.parquet" in run.stdout


@pytest.mark.parametrize("path", ["/missing/a.parquet"])
def test_a_file_that_cannot_be_read_is_not_a_capability_result(base, path):
    run = probe(base + path)
    assert run.returncode == 2
    assert results(run) == {}


def test_an_unreachable_host_exits_2():
    assert probe("http://127.0.0.1:1/a.parquet").returncode == 2
