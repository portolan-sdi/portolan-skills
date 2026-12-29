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
            files.setdefault("calls", []).append((self.command, self.path))
            if status in ("no-head", "no-head-501"):
                if self.command == "HEAD":
                    status, body = 501 if status == "no-head-501" else 405, b""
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
                try:
                    self.wfile.write(body)
                    files.setdefault("sent", []).append(self.path)
                except OSError:  # the client stopped reading
                    pass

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


@pytest.mark.parametrize("answer", ["no-head", "no-head-501"])
def test_server_that_refuses_head(site, tool, tmp_path, answer):
    put(site, "/a.zip", b"12345")
    site["/a.zip"] = (answer, *site["/a.zip"][1:])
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


# A check that could not compare must not report a match.

JUNE_1 = {"Last-Modified": "Mon, 01 Jun 2026 00:00:00 GMT"}
JUNE_2 = {"Last-Modified": "Tue, 02 Jun 2026 00:00:00 GMT"}


@pytest.fixture
def one_file(site, tool, tmp_path):
    """Record a manifest with one file, served with the given headers."""

    def make(headers):
        site["/a.zip"] = (200, b"12345", headers)
        path = tmp_path / "one.json"
        path.write_text(json.dumps({"files": [{"url": site["base"] + "/a.zip"}]}))
        assert tool.main(["record", str(path)]) == tool.SAME
        return path

    return make


def test_manifest_that_was_never_recorded(site, tool, tmp_path, capsys):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"files": [{"url": put(site, "/a.zip", b"12345")}]}))
    assert tool.main(["check", str(path)]) == tool.FAILED
    out = capsys.readouterr().out
    assert "record" in out and "match release" not in out


@pytest.mark.parametrize("headers", [{}, JUNE_1], ids=["nothing", "a date"])
def test_etag_that_is_no_longer_sent(manifest, site, tool, capsys, headers):
    site["/r1/a.zip"] = (200, b"DATA A", headers)
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    assert "ETag" in capsys.readouterr().out


def test_date_that_is_no_longer_sent(one_file, site, tool):
    path = one_file(JUNE_1)
    site["/a.zip"] = (200, b"54321", {})
    assert tool.main(["check", str(path)]) == tool.FAILED


def test_size_change_is_a_change_without_an_etag(manifest, site, tool):
    site["/r1/a.zip"] = (200, b"longer data", {})
    assert tool.main(["check", str(manifest)]) == tool.CHANGED


def test_a_match_on_the_size_alone_says_so(one_file, tool, capsys):
    assert tool.main(["check", str(one_file({}))]) == tool.SAME
    assert "only the size" in capsys.readouterr().out


def test_date_change_asks_for_a_look(one_file, site, tool, capsys):
    path = one_file(JUNE_1)
    site["/a.zip"] = (200, b"54321", JUNE_2)
    assert tool.main(["check", str(path)]) == tool.CHANGED
    assert "date changed" in capsys.readouterr().out


def test_weak_and_strong_etag_are_the_same(manifest, site, tool):
    etag = site["/r1/a.zip"][2]["ETag"]
    site["/r1/a.zip"] = (200, b"data a", {"ETag": "W/" + etag})
    assert tool.main(["check", str(manifest)]) == tool.SAME


def test_server_without_any_metadata(manifest, tool, monkeypatch, capsys):
    monkeypatch.setattr(tool, "fetch", lambda url, *a, **k: tool.Answer(200, {}, b"", url))
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    assert "no size, ETag, or date" in capsys.readouterr().out


# Requests


@pytest.mark.parametrize(("status", "tries"), [(503, 3), (429, 3), (403, 1), (401, 1)])
def test_only_a_passing_error_is_tried_again(manifest, site, tool, status, tries):
    site["/r1/a.zip"] = (status, b"", {})
    site["calls"].clear()
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    assert site["calls"].count(("HEAD", "/r1/a.zip")) == tries


def test_one_passing_error_does_not_fail_the_check(manifest, tool, monkeypatch):
    real, failed = tool.urllib.request.urlopen, set()

    def flaky(request, **kwargs):
        if request.full_url not in failed:
            failed.add(request.full_url)
            raise ConnectionResetError
        return real(request, **kwargs)

    monkeypatch.setattr(tool.urllib.request, "urlopen", flaky)
    assert tool.main(["check", str(manifest)]) == tool.SAME
    assert len(failed) == 4


def test_large_file_is_not_downloaded_when_range_is_ignored(site, tool, tmp_path):
    url = put(site, "/big.zip", b"x" * 64 * MIB)
    assert tool.fetch(url, first_byte=True).body == b""
    assert "/big.zip" not in site.get("sent", [])


def test_answer_that_breaks_off(manifest, site, tool, capsys):
    listing(site, manifest, "abcd")
    status, body, headers = site["/list"]

    class Short(bytes):
        def __len__(self):
            return super().__len__() + 100

    site["/list"] = (status, Short(body), headers)
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    assert "/list" in capsys.readouterr().out


@pytest.mark.parametrize("url", ["http://[broken/a.zip", "no-scheme.zip", "http://x:port/a"])
@pytest.mark.parametrize("command", ["check", "record"])
def test_malformed_url(tool, tmp_path, capsys, url, command):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"files": [{"url": url}]}))
    assert tool.main([command, str(path)]) == tool.FAILED
    assert url in capsys.readouterr().out


def test_url_with_a_space_and_an_accent(site, tool, tmp_path):
    put(site, "/caf%C3%A9%20a.zip", b"12345")
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"files": [{"url": site["base"] + "/caf\u00e9 a.zip"}]}))
    assert tool.main(["record", str(path)]) == tool.SAME


ONE = '"files": [{"url": "http://127.0.0.1:1/a"}]'


@pytest.mark.parametrize(
    "text",
    [
        '{"files": ["http://127.0.0.1/a.zip"]}',
        '{"files": [{"name": "a"}]}',
        '{"files": [{"url": 3}]}',
        '{"files": {"url": "x"}}',
        '["x"]',
        "{" + ONE + ', "listing": "x"}',
        "{" + ONE + ', "listing": {"url": "x"}}',
        "{" + ONE + ', "listing": {"url": "x", "pattern": "("}}',
        '{"files": [{"url": "http://127.0.0.1:1/a", "collections": "roads"}]}',
    ],
)
def test_manifest_of_the_wrong_shape(tool, tmp_path, capsys, text):
    path = tmp_path / "m.json"
    path.write_text(text)
    assert tool.main(["check", str(path)]) == tool.FAILED
    assert str(path) in capsys.readouterr().out


# New releases


def test_new_release_replaces_the_only_file(site, tool, tmp_path, capsys):
    path = tmp_path / "m.json"
    url = put(site, "/r/roads_2026-07.zip", b"12345")
    page = {"url": site["base"] + "/list", "pattern": r"roads_.*[.]zip"}
    path.write_text(json.dumps({"listing": page, "files": [{"url": url}]}))
    assert tool.main(["record", str(path)]) == tool.SAME
    site["/r/roads_2026-07.zip"] = (404, b"", {})
    put(site, "/list", b'<a href="/r/roads_2026-10.zip">roads</a>')
    assert tool.main(["check", str(path)]) == tool.CHANGED
    out = capsys.readouterr().out
    assert "/r/roads_2026-10.zip: this file is new" in out
    assert "/r/roads_2026-07.zip: the file is no longer there" in out


def test_many_files_become_one(manifest, site, tool, capsys):
    listing(site, manifest, "z")
    for name in "abcd":
        site[f"/r1/{name}.zip"] = (404, b"", {})
    assert tool.main(["check", str(manifest)]) == tool.CHANGED
    out = capsys.readouterr().out
    assert "/r1/z.zip: this file is new" in out and "lists 1 file" in out


def test_listing_that_redirects(manifest, site, tool):
    listing(site, manifest, "abcd")
    put(site, "/r1/page", b"".join(b'<a href="%c.zip">x</a>' % n for n in b"abcd"))
    site["/list"] = (302, b"", {"Location": "/r1/page"})
    data = json.loads(manifest.read_text())
    data["listing"]["pattern"] = r"\w[.]zip"
    manifest.write_text(json.dumps(data))
    assert tool.main(["check", str(manifest)]) == tool.SAME


def test_json_listing_with_escaped_slashes(manifest, site, tool):
    listing(site, manifest, "abcd")
    links = [site["base"] + f"/r1/{n}.zip" for n in "abcd"]
    put(site, "/list", json.dumps(links).replace("/", "\\/").encode())
    assert tool.main(["check", str(manifest)]) == tool.SAME


def test_listing_that_spells_an_address_in_another_way(manifest, site, tool):
    put(site, "/r1/%C3%A9.zip", b"12345")
    data = json.loads(manifest.read_text())
    data["files"].append({"url": site["base"] + "/r1/%C3%A9.zip"})
    manifest.write_text(json.dumps(data))
    assert tool.main(["record", str(manifest)]) == tool.SAME
    listing(site, manifest, "abcd\u00e9")
    assert tool.main(["check", str(manifest)]) == tool.SAME


# The sha256 in the manifest


def downloaded(tmp_path, **bodies) -> str:
    folder = tmp_path / "downloads"
    folder.mkdir()
    for name in "abcd":
        (folder / f"{name}.zip").write_bytes(bodies.get(name, f"data {name}".encode()))
    return str(folder)


def test_record_drops_a_checksum_of_older_bytes(manifest, site, tool, tmp_path):
    tool.main(["record", str(manifest), "--downloads", downloaded(tmp_path)])
    put(site, "/r1/a.zip", b"DATA A")
    assert tool.main(["record", str(manifest)]) == tool.SAME
    first, second, *_ = json.loads(manifest.read_text())["files"]
    assert "sha256" not in first
    assert second["sha256"] == hashlib.sha256(b"data b").hexdigest()


def test_record_keeps_a_checksum_that_the_publisher_gave(site, tool, tmp_path):
    path = tmp_path / "m.json"
    url = put(site, "/a.zip", b"12345")
    path.write_text(json.dumps({"files": [{"url": url, "sha256": "f" * 64}]}))
    assert tool.main(["record", str(path)]) == tool.SAME
    assert json.loads(path.read_text())["files"][0]["sha256"] == "f" * 64


def test_record_says_which_download_it_could_not_verify(manifest, site, tool, tmp_path, capsys):
    site["/r1/a.zip"] = (200, b"data a", {"ETag": '"' + "0" * 32 + '-2"'})
    folder = downloaded(tmp_path, a=b"BROKEN")
    assert tool.main(["record", str(manifest), "--downloads", folder]) == tool.SAME
    out = capsys.readouterr().out
    assert "/r1/a.zip" in out and "could not be verified" in out
    assert "/r1/b.zip" not in out


def test_range_response_without_total_cannot_match_size(tool, monkeypatch):
    def fetch(url, method="GET", first_byte=False):
        if method == "HEAD":
            return tool.Answer(405, {}, b"", url)
        return tool.Answer(206, {"Content-Length": "1"}, b"", url)
    monkeypatch.setattr(tool, "fetch", fetch)
    with pytest.raises(tool.CheckError, match="Content-Range"):
        tool.probe("https://example.test/data.zip")


def test_incomplete_listing_never_reports_a_match(manifest, site, tool, capsys):
    listing(site, manifest, "abc")
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    out = capsys.readouterr().out
    assert "listing omits 1 known file" in out and "/r1/d.zip" in out


def test_listing_pattern_can_exclude_a_codebook(manifest, site, tool):
    listing(site, manifest, "abcd")
    data = json.loads(manifest.read_text())
    data["files"].append({"url": put(site, "/r1/codebook.pdf", b"reference")})
    manifest.write_text(json.dumps(data))
    assert tool.main(["record", str(manifest)]) == tool.SAME
    assert tool.main(["check", str(manifest)]) == tool.SAME


def test_listing_with_no_matching_links_cannot_pass(manifest, site, tool):
    listing(site, manifest, "abcd")
    doc = json.loads(manifest.read_text())
    doc["listing"]["pattern"] = "WRONG-PATTERN"
    manifest.write_text(json.dumps(doc))
    assert tool.main(["check", str(manifest)]) == tool.FAILED


def test_listing_ignores_homepage_and_invalid_links(manifest, site, tool):
    listing(site, manifest, "abcd")
    status, body, headers = site["/list"]
    site["/list"] = (status, body + f'<a href="{site["base"]}">Home</a><a href="//[">bad</a>'.encode(), headers)
    assert tool.main(["check", str(manifest)]) == tool.SAME


def test_listing_directory_does_not_make_unrelated_link_match(manifest, site, tool):
    listing(site, manifest, "abcd")
    doc = json.loads(manifest.read_text())
    doc["listing"] = {"url": site["base"] + "/roads_data/", "pattern": r"/r1/\w+\.zip|roads_.*[.]zip"}
    manifest.write_text(json.dumps(doc))
    _, body, _ = site["/list"]
    put(site, "/roads_data/", body + b'<a href="rivers.zip">unrelated</a>')
    assert tool.main(["check", str(manifest)]) == tool.SAME


def test_malformed_manifest_url_with_listing_is_reported(manifest, site, tool, capsys):
    listing(site, manifest, "abcd")
    doc = json.loads(manifest.read_text())
    doc["files"].append({"url": "http://[broken/a.zip"})
    manifest.write_text(json.dumps(doc))
    assert tool.main(["check", str(manifest)]) == tool.FAILED
    assert "http://[broken/a.zip" in capsys.readouterr().out
