"""Serve the built web console under ``/ui``.

The console is a single-page application built by ``npm --prefix web run build`` into the
``ui_static`` directory next to this module. Unknown paths under ``/ui/`` return ``index.html``
so client-side routes can be bookmarked. The pages load without an API key; the console then
calls the REST API with the key the user enters, and the API enforces it.
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse

from rag_engine.core.errors import NotFoundError

logger = logging.getLogger(__name__)

UI_PREFIX = "/ui"
DEFAULT_UI_DIR = Path(__file__).with_name("ui_static")
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "form-action 'self'",
    ]
)
IMMUTABLE = "public, max-age=31536000, immutable"
# Explicit types: the Windows registry can map .js to text/plain, which browsers refuse to run
# under X-Content-Type-Options: nosniff.
MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".json": "application/json",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def _file(path: Path, cache_control: str) -> FileResponse:
    return FileResponse(
        path,
        media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        headers={
            "Cache-Control": cache_control,
            "Content-Security-Policy": CONTENT_SECURITY_POLICY,
            "Referrer-Policy": "no-referrer",
        },
    )


def mount_ui(app: FastAPI, static_dir: Path, *, enabled: bool) -> bool:
    """Add the console routes to ``app``. Returns whether the console was mounted."""
    index = static_dir / "index.html"
    if not enabled:
        logger.info("web console is disabled (api.ui_enabled = false)")
        return False
    if not index.is_file():
        logger.info(
            "web console is not available: %s is missing; build it with "
            "'npm --prefix web ci && npm --prefix web run build'",
            index,
        )
        return False
    root = static_dir.resolve()

    methods = ["GET", "HEAD"]

    @app.api_route(UI_PREFIX, methods=methods, include_in_schema=False)
    def ui_root() -> RedirectResponse:
        return RedirectResponse(f"{UI_PREFIX}/", status_code=307)

    @app.api_route(f"{UI_PREFIX}/{{path:path}}", methods=methods, include_in_schema=False)
    def ui_file(path: str) -> FileResponse:
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            cache = IMMUTABLE if candidate.parent == root / "assets" else "no-cache"
            return _file(candidate, cache)
        if path.startswith("assets/"):
            raise NotFoundError("asset not found")
        return _file(index, "no-cache")

    return True
