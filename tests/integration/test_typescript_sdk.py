"""The TypeScript SDK keeps up with the API, and browsers on other origins can use all of it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from helpers import FakeGenerator, make_engine
from rag_engine.api.app import create_app
from rag_engine.config import ApiSettings
from rag_engine.engine import RAGEngine

ROOT = Path(__file__).resolve().parents[2]
SDK_CLIENT = ROOT / "sdk" / "typescript" / "src" / "client.ts"
PREFIX = "/api/v1"


def _app(tmp_path: Path, **api: object) -> tuple[RAGEngine, FastAPI]:
    rag = make_engine(tmp_path, generator=FakeGenerator("Reset [1]."))
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    return rag, create_app(rag.settings.model_copy(update={"api": api_settings}), engine=rag)


def sdk_paths() -> set[str]:
    """Every path template in the SDK's calls, with ${...} written as {}."""
    source = SDK_CLIENT.read_text(encoding="utf-8")
    templates = re.findall(r"path: `([^`]*)`", source)
    return {re.sub(r"\$\{[^}]*\}", "{}", template) for template in templates}


def test_every_api_path_has_a_typescript_method(tmp_path: Path) -> None:
    rag, app = _app(tmp_path)
    try:
        api_paths = {
            re.sub(r"\{[^}]*\}", "{}", path.removeprefix(PREFIX))
            for path in app.openapi()["paths"]
            if path.startswith(PREFIX + "/")
        }
    finally:
        rag.close()
    covered = sdk_paths()
    assert api_paths, "the OpenAPI document lists no API paths"
    assert api_paths - covered == set(), (
        "API paths without a method in sdk/typescript/src/client.ts"
    )
    assert covered - api_paths == set(), "SDK paths the API does not have"


def test_cors_allows_every_method_and_exposes_the_headers_clients_read(tmp_path: Path) -> None:
    rag, app = _app(tmp_path, cors_origins=["https://app.example"])
    try:
        with TestClient(app) as client:
            for method in ("PATCH", "PUT", "DELETE"):
                preflight = client.options(
                    "/api/v1/collections/docs/documents",
                    headers={
                        "Origin": "https://app.example",
                        "Access-Control-Request-Method": method,
                        "Access-Control-Request-Headers": "authorization,content-type,x-request-id",
                    },
                )
                assert preflight.status_code == 200, method
                assert method in preflight.headers["access-control-allow-methods"]
            response = client.get("/api/v1/health", headers={"Origin": "https://app.example"})
            exposed = response.headers["access-control-expose-headers"].lower()
            assert "x-request-id" in exposed and "retry-after" in exposed
    finally:
        rag.close()
