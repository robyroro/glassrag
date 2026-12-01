"""The web console mount: SPA fallback, security and cache headers, and the enable switch."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from helpers import make_engine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.config import ApiSettings

INDEX = '<!doctype html><title>console</title><div id="root"></div>'


def make_static(tmp_path: Path) -> Path:
    static = tmp_path / "ui_static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text(INDEX, encoding="utf-8", newline="\n")
    (static / "assets" / "index-abc123.js").write_text("export {};", encoding="utf-8")
    (static / "assets" / "index-abc123.css").write_text("body{}", encoding="utf-8")
    (static / "assets" / "plex-abc123.woff2").write_bytes(b"wOF2")
    return static


def ui_client(tmp_path: Path, static: Path | None, **api: object) -> Iterator[TestClient]:
    rag = make_engine(tmp_path)
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    app = create_app(settings, engine=rag, ui_dir=static)
    with TestClient(app) as client:
        yield client
    rag.close()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    yield from ui_client(tmp_path, make_static(tmp_path))


def test_index_is_served_with_security_headers(client: TestClient) -> None:
    response = client.get("/ui/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text == INDEX
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_head_requests_are_answered(client: TestClient) -> None:
    response = client.head("/ui/")
    assert response.status_code == 200
    assert "content-security-policy" in response.headers
    assert client.head("/ui/assets/index-abc123.js").status_code == 200


def test_ui_without_slash_redirects(client: TestClient) -> None:
    response = client.get("/ui", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/ui/"


def test_deep_links_return_the_index(client: TestClient) -> None:
    response = client.get("/ui/collections/docs/documents/abc")
    assert response.status_code == 200
    assert response.text == INDEX


def test_assets_are_cached_and_typed(client: TestClient) -> None:
    script = client.get("/ui/assets/index-abc123.js")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert script.headers["cache-control"] == "public, max-age=31536000, immutable"
    style = client.get("/ui/assets/index-abc123.css")
    assert style.headers["content-type"].startswith("text/css")
    font = client.get("/ui/assets/plex-abc123.woff2")
    assert font.headers["content-type"] == "font/woff2"


def test_missing_asset_is_404(client: TestClient) -> None:
    response = client.get("/ui/assets/missing.js")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_paths_cannot_escape_the_static_directory(client: TestClient, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("top secret", encoding="utf-8")
    response = client.get("/ui/..%2fsecret.txt")
    assert "top secret" not in response.text
    response = client.get("/ui/%2e%2e/secret.txt")
    assert "top secret" not in response.text


def test_api_responses_still_forbid_caching(client: TestClient) -> None:
    assert client.get("/api/v1/health").headers["cache-control"] == "no-store"


def test_console_loads_without_a_key_but_the_api_requires_one(tmp_path: Path) -> None:
    keys = [{"name": "ops", "sha256": hash_key("secret-key")}]
    for client in ui_client(tmp_path, make_static(tmp_path), api_keys=keys):
        assert client.get("/ui/").status_code == 200
        assert client.get("/api/v1/collections").status_code == 401


def test_disabled_console_is_not_mounted(tmp_path: Path) -> None:
    for client in ui_client(tmp_path, make_static(tmp_path), ui_enabled=False):
        assert client.get("/ui/").status_code == 404


def test_missing_build_is_not_mounted_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="rag_engine.api.ui")
    for client in ui_client(tmp_path, tmp_path / "no-build"):
        assert client.get("/ui/").status_code == 404
    assert "web console is not available" in caplog.text
