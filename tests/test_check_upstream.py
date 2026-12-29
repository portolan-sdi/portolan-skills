"""automated-catalog-updates/scripts/check_upstream.py against a local web server."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "skills/automated-catalog-updates/scripts/check_upstream.py"
)
MIB = 1024 * 1024


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("check_upstream", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.PAUSE = 0
    return module


@pytest.fixture
def site():
    """A server whose files a test can change. path -> (status, body, headers)."""
    files: dict[str, tuple[int, bytes, dict[str, str]]] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            status, body, headers = files.get(self.path, (404, b"", {}))
            if status == "no-head":
                if self.command == "HEAD":
                    status, body = 405, b""
                else:
                    assert self.headers["Range"] == "bytes=0-0"
                    headers = {**headers, "Content-Range": f"bytes 0-0/{len(body)}"}
                    status, body = 206, body[:1]
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_HEAD = do_GET

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    files["base"] = f"http://127.0.0.1:{server.server_port}"
    yield files
    server.shutdown()


def put(site, path: str, body: bytes, **headers: str) -> str:
    etag = f'"{hashlib.md5(body).hexdigest()}"'
    site[path] = (200, body, {"ETag": etag, **{k.replace("_", "-"): v for k, v in headers.items()}})
    return site["base"] + path


@pytest.fixture
def manifest(site, tool, tmp_path):
    path = tmp_path / "manifest.json"
    urls = [put(site, f"/r1/{n}.zip", f"data {n}".encode()) for n in "abcd"]
    path.write_text(
        json.dumps({"release": "r1", "files": [{"url": u, "collections": ["x"]} for u in urls]})
    )
    assert tool.main(["record", str(path)]) == tool.SAME
    return path


def test_record_fills_the_manifest_the_same_way_each_time(manifest, tool):
    first = manifest.read_text()
    entry = json.loads(first)["files"][0]
    assert entry["size"] == 6
    assert entry["etag"] == hashlib.md5(b"data a").hexdigest()
    assert entry["collections"] == ["x"]
    assert tool.main(["record", str(manifest)]) == tool.SAME
    assert manifest.read_text() == first


def test_nothing_changed(manifest, tool, capsys):
    assert tool.main(["check", str(manifest)]) == tool.SAME
    assert "4 files match" in capsys.readouterr().out


def test_check_never_writes(manifest, site, tool):
    before = manifest.read_text()
    put(site, "/r1/a.zip", b"other bytes")
    tool.main(["check", str(manifest)])
    assert manifest.read_text() == before


def test_changed_file_names_its_collections(manifest, site, tool, capsys):
    put(site, "/r1/a.zip", b"longer data")
    assert tool.main(["check", str(manifest)]) == tool.CHANGED
    out = capsys.readouterr().out
    assert "/r1/a.zip" in out and "6 to 11" in out and "x" in out


def test_same_size_with_a_new_checksum(manifest, site, tool):
    put(site, "/r1/a.zip", b"DATA A")
    assert tool.main(["check", str(manifest)]) == tool.CHANGED


def test_new_multipart_etag_with_the_same_size_asks_for_a_look(manifest, site, tool, capsys):
    site["/r1/a.zip"] = (200, b"data a", {"ETag": '"' + "0" * 32 + '-2"'})
    assert tool.main(["check", str(manifest)]) == tool.CHANGED
    assert "may be the same" in capsys.readouterr().out


def test_removed_file(manifest, site, tool, capsys):
    site["/r1/a.zip"] = (404, b"", {})
    assert tool.main(["check", str(manifest)]) == tool.CHANGED
    assert "no longer there" in capsys.readouterr().out


def test_most_files_missing_is_a_failed_check(manifest, site, tool, capsys):
    for name in "abc":
        site[f"/r1/{name}.zip"] = (404, b"", {})
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    assert "3 of 4" in capsys.readouterr().out


def test_server_error_is_not_a_change(manifest, site, tool, capsys):
    site["/r1/a.zip"] = (503, b"", {})
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    assert "503" in capsys.readouterr().out


def test_change_and_failure_are_both_reported(manifest, site, tool, capsys):
    site["/r1/a.zip"] = (503, b"", {})
    put(site, "/r1/b.zip", b"longer data")
    assert tool.main(["check", str(manifest)]) == tool.CHANGED
    out = capsys.readouterr().out
    assert "503" in out and "/r1/b.zip" in out


def test_server_that_refuses_head(site, tool, tmp_path):
    put(site, "/a.zip", b"12345")
    site["/a.zip"] = ("no-head", *site["/a.zip"][1:])
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"files": [{"url": site["base"] + "/a.zip"}]}))
    assert tool.main(["record", str(path)]) == tool.SAME
    assert json.loads(path.read_text())["files"][0]["size"] == 5


def listing(site, manifest, names: str) -> None:
    page = "".join(f'<a href="/r1/{n}.zip">{n}</a>' for n in names) + '<a href="/readme.txt">r</a>'
    put(site, "/list", page.encode())
    data = json.loads(manifest.read_text())
    data["listing"] = {"url": site["base"] + "/list", "pattern": r"/r1/\w+\.zip"}
    manifest.write_text(json.dumps(data))


def test_listing_shows_a_new_file(manifest, site, tool, capsys):
    listing(site, manifest, "abcde")
    assert tool.main(["check", str(manifest)]) == tool.CHANGED
    out = capsys.readouterr().out
    assert "/r1/e.zip" in out and "readme" not in out


def test_short_listing_is_a_failed_check(manifest, site, tool, capsys):
    listing(site, manifest, "a")
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    assert "1 file" in capsys.readouterr().out


def test_bad_manifest_is_a_failed_check(tool, tmp_path):
    path = tmp_path / "m.json"
    path.write_text("not json")
    assert tool.main(["check", str(path)]) == tool.FAILED
    path.write_text('{"files": []}')
    assert tool.main(["check", str(path)]) == tool.FAILED


def test_exit_codes_do_not_collide_with_a_crash(tool):
    # Python exits with 1 on an uncaught error, and uv with 1 or 2.
    assert (tool.SAME, tool.CHANGED) == (0, 3)
    assert tool.FAILED not in (tool.SAME, tool.CHANGED)


def test_etag_of_a_multipart_upload(tool, tmp_path):
    data = bytes(range(256)) * 4096 * 9  # 9 MiB, so two parts of 8 MiB
    path = tmp_path / "f"
    path.write_bytes(data)
    parts = [hashlib.md5(data[: 8 * MIB]).digest(), hashlib.md5(data[8 * MIB :]).digest()]
    multipart = hashlib.md5(b"".join(parts)).hexdigest() + "-2"
    assert tool.etag_matches(path, multipart) is True
    assert tool.etag_matches(path, hashlib.md5(data).hexdigest()) is True
    assert tool.etag_matches(path, "0" * 32) is False
    # Another part size or method can give this value, so it proves nothing.
    assert tool.etag_matches(path, "0" * 32 + "-2") is None
    assert tool.etag_matches(path, "opaque") is None


def test_record_with_the_downloads(manifest, tool, tmp_path):
    folder = tmp_path / "downloads"
    folder.mkdir()
    for name in "abcd":
        (folder / f"{name}.zip").write_bytes(f"data {name}".encode())
    assert tool.main(["record", str(manifest), "--downloads", str(folder)]) == tool.SAME
    entry = json.loads(manifest.read_text())["files"][0]
    assert entry["sha256"] == hashlib.sha256(b"data a").hexdigest()


def test_record_stops_on_a_download_that_does_not_match(manifest, tool, tmp_path, capsys):
    before = manifest.read_text()
    folder = tmp_path / "downloads"
    folder.mkdir()
    for name in "abcd":
        (folder / f"{name}.zip").write_bytes(b"DATA X")
    assert tool.main(["record", str(manifest), "--downloads", str(folder)]) == tool.FAILED
    assert "does not match" in capsys.readouterr().out
    assert manifest.read_text() == before
