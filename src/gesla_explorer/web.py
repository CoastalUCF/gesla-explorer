"""Cross-cutting HTTP behaviour: compression, CORS, security headers, proxies.

Compression is done in-app so responses are small even when the app sits
directly behind a load balancer that does not compress (an AWS Application
Load Balancer, for example). When a CDN such as CloudFront compresses in
front of it, the CDN simply passes the already-compressed response through.
"""
from __future__ import annotations

import gzip

from flask import Flask, Response, request
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Settings

_COMPRESSIBLE = {
    "application/json",
    "application/javascript",
    "text/javascript",
    "text/css",
    "text/html",
    "text/plain",
    "text/csv",
    "image/svg+xml",
}
_MIN_COMPRESS_BYTES = 1024
_MAX_STATIC_COMPRESS_BYTES = 5 * 1024 * 1024


def _gzip(response: Response) -> Response:
    if response.status_code != 200 or response.headers.get("Content-Encoding"):
        return response
    if response.mimetype not in _COMPRESSIBLE or "gzip" not in request.accept_encodings:
        return response
    if response.direct_passthrough:
        # Small static files are served as file wrappers; read them into memory.
        length = response.content_length
        if length is None or length > _MAX_STATIC_COMPRESS_BYTES:
            return response
        response.direct_passthrough = False
    elif response.is_streamed:
        return response  # streamed downloads are left untouched

    data = response.get_data()
    if len(data) < _MIN_COMPRESS_BYTES:
        return response
    response.set_data(gzip.compress(data, compresslevel=5))
    response.headers["Content-Encoding"] = "gzip"
    response.vary.add("Accept-Encoding")
    etag, weak = response.get_etag()
    if etag and not weak:
        response.set_etag(etag, weak=True)
    return response


def init_web(app: Flask, settings: Settings) -> None:
    if settings.proxy_fix:
        # Trust one proxy hop for client IP, scheme, host and path prefix
        # (X-Forwarded-Prefix lets the app be mounted under e.g. /gesla/).
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    origins = settings.cors_origins
    allow_any = "*" in origins

    def _cors_origin() -> str | None:
        origin = request.headers.get("Origin")
        if not origins or not origin or not request.path.startswith("/api/"):
            return None
        if allow_any:
            return "*"
        return origin if origin in origins else None

    @app.before_request
    def _preflight():
        if request.method == "OPTIONS" and request.path.startswith("/api/"):
            response = app.make_default_options_response()
            allowed = _cors_origin()
            if allowed:
                response.headers["Access-Control-Allow-Origin"] = allowed
                response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
                response.headers["Access-Control-Allow-Headers"] = "Content-Type"
                response.headers["Access-Control-Max-Age"] = "86400"
                response.vary.add("Origin")
            return response
        return None

    @app.after_request
    def _finalise(response: Response) -> Response:
        allowed = _cors_origin()
        if allowed:
            response.headers["Access-Control-Allow-Origin"] = allowed
            response.headers["Access-Control-Expose-Headers"] = "Content-Disposition, ETag"
            response.vary.add("Origin")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return _gzip(response)
