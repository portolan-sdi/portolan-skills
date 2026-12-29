"""portolan-migrate/reference/tools/check_urls.py against a local web server."""

from __future__ import annotations

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "skills/portolan-migrate/reference/tools/check_urls.py"
)
GLOB = "s3://bucket/roads/*/*.parquet"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("check_urls", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def site():
    """path -> body, or a (status, headers) pair. Bodies answer range requests."""
    files: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            entry = files.get(self.path, (404, {}))
            body = b""
            if isinstance(entry, bytes):
                partial = self.headers["Range"] == "bytes=0-0" and self.path not in files["whole"]
                status = 206 if partial else 200
                body = entry[:1] if partial else entry
                headers = {}
            else:
                status, headers = entry
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    files["base"] = f"http://127.0.0.1:{server.server_port}"
    files["whole"] = set()

    def put_json(path, value):
        files[path] = json.dumps(value).encode()

    put_json(
        "/cat/catalog.json",
        {
            "id": "root",
            "type": "Catalog",
            "links": [
                {"rel": "self", "href": files["base"] + "/cat/catalog.json"},
                {"rel": "child", "href": "./roads/collection.json"},
                {"rel": "via", "href": "https://publisher.example/page"},
            ],
        },
    )
    put_json(
        "/cat/roads/collection.json",
        {
            "id": "roads",
            "type": "Collection",
            "partition:glob": GLOB,
            "assets": {
                "data": {"href": "../data/roads.parquet"},
                "source": {"href": "https://publisher.example/roads.zip"},
            },
            "links": [
                {"rel": "root", "href": "../catalog.json"},
                {"rel": "pmtiles", "href": "roads.pmtiles"},
                {"rel": "item", "href": "a/a.json"},
            ],
        },
    )
    put_json(
        "/cat/roads/a/a.json",
        {"id": "a", "type": "Feature", "assets": {"img": {"href": "a.tif"}}, "links": []},
    )
    for path in ("/cat/data/roads.parquet", "/cat/roads/roads.pmtiles", "/cat/roads/a/a.tif"):
        files[path] = b"PAR1data"
    yield files
    server.shutdown()


@pytest.fixture
def inventory(site, tool, tmp_path):
    path = tmp_path / "urls.json"
    assert tool.main(["inventory", site["base"] + "/cat/catalog.json", str(path)]) == 0
    return path


def test_inventory_holds_every_published_address(site, inventory):
    found = json.loads(inventory.read_text())
    base = site["base"] + "/cat/"
    assert found["metadata"] == {
        base + "catalog.json": "root",
        base + "roads/collection.json": "roads",
        base + "roads/a/a.json": "a",
    }
    assert found["data"] == sorted(
        [base + "data/roads.parquet", base + "roads/a/a.tif", base + "roads/roads.pmtiles"]
    )
    assert found["globs"] == [GLOB]


def test_inventory_counts_files_on_other_hosts_and_leaves_them_out(site, tool, tmp_path, capsys):
    tool.main(["inventory", site["base"] + "/cat/catalog.json", str(tmp_path / "urls.json")])
    assert "1 files on other hosts" in capsys.readouterr().out
    assert "publisher.example" not in (tmp_path / "urls.json").read_text()


def test_unchanged_catalog_passes_and_names_the_globs(site, tool, inventory, capsys):
    assert tool.main(["check", str(inventory)]) == 0
    assert GLOB in capsys.readouterr().out


def test_one_lost_connection_is_tried_again(site, tool, inventory, monkeypatch):
    real, failed = tool.urllib.request.urlopen, set()

    def flaky(request, **kwargs):
        if request.full_url not in failed:
            failed.add(request.full_url)
            raise ConnectionResetError
        return real(request, **kwargs)

    monkeypatch.setattr(tool.urllib.request, "urlopen", flaky)
    monkeypatch.setattr(tool, "PAUSE", 0)
    assert tool.main(["check", str(inventory)]) == 0


@pytest.mark.parametrize("path", ["/cat/data/roads.parquet", "/cat/roads/collection.json"])
def test_missing_address_fails(site, tool, inventory, capsys, path):
    site[path] = (404, {})
    assert tool.main(["check", str(inventory)]) == 1
    assert f"{site['base']}{path}: answers 404" in capsys.readouterr().out


def test_data_without_range_support_fails(site, tool, inventory, capsys):
    site["whole"].add("/cat/data/roads.parquet")
    assert tool.main(["check", str(inventory)]) == 1
    assert "range" in capsys.readouterr().out


def test_metadata_without_range_support_passes(site, tool, inventory):
    site["whole"].add("/cat/roads/collection.json")
    assert tool.main(["check", str(inventory)]) == 0


def test_changed_id_at_the_same_address_fails(site, tool, inventory, capsys):
    changed = json.loads(site["/cat/roads/collection.json"])
    site["/cat/roads/collection.json"] = json.dumps({**changed, "id": "streets"}).encode()
    assert tool.main(["check", str(inventory)]) == 1
    assert "had the id roads and now has streets" in capsys.readouterr().out


def test_web_page_in_place_of_metadata_fails(site, tool, inventory, capsys):
    site["/cat/roads/collection.json"] = b"<html>not found</html>"
    assert tool.main(["check", str(inventory)]) == 1
    assert "not JSON" in capsys.readouterr().out


def test_redirect_is_reported(site, tool, inventory, capsys):
    site["/new.parquet"] = b"PAR1data"
    site["/cat/data/roads.parquet"] = (301, {"Location": "/new.parquet"})
    assert tool.main(["check", str(inventory)]) == 1
    assert "redirect" in capsys.readouterr().out


def test_inventory_lists_a_link_that_is_broken_already(site, tool, tmp_path, capsys):
    site["/cat/roads/a/a.json"] = (404, {})
    path = tmp_path / "urls.json"
    assert tool.main(["inventory", site["base"] + "/cat/catalog.json", str(path)]) == 0
    found = json.loads(path.read_text())
    broken = site["base"] + "/cat/roads/a/a.json"
    assert found["broken"] == [broken]
    assert broken not in found["metadata"]
    assert f"{broken}: answers 404" in capsys.readouterr().out
    assert tool.main(["check", str(path)]) == 0


@pytest.mark.parametrize("status", [404, 503])
def test_inventory_stops_without_the_root_or_during_an_outage(site, tool, tmp_path, status):
    site["/cat/catalog.json" if status == 404 else "/cat/roads/a/a.json"] = (status, {})
    path = tmp_path / "urls.json"
    assert tool.main(["inventory", site["base"] + "/cat/catalog.json", str(path)]) == 1
    assert not path.exists()


def test_inventory_keeps_an_existing_file(site, tool, inventory):
    before = inventory.read_text()
    assert tool.main(["inventory", site["base"] + "/cat/catalog.json", str(inventory)]) == 1
    assert inventory.read_text() == before
