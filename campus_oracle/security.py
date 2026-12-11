"""Browser request checks and abuse limits for the single-instance pilot."""

import math
import os
import re
import time
from threading import Lock

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse


WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
UI_ROUTES = {"/", "/papers", "/papers/admin"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; "
       "base-uri 'none'; frame-ancestors 'self'; form-action 'self'")
LIMITS = {
    # Seconds per window, requests per client, requests across all clients.
    "ask": (60, 18, 90),
    "analysis": (60, 10, 50),
    "upload": (60, 8, 30),
    "paper-request": (60, 10, 60),
    "admin": (60, 60, 180),
}


class RequestLimits:
    def __init__(self):
        self.windows = {}
        self.lock = Lock()

    def retry_after(self, category, client):
        duration, per_client, shared_limit = LIMITS[category]
        with self.lock:
            now = time.monotonic()
            expires, total, counts = self.windows.get(category, (now, 0, {}))
            if now >= expires:
                expires, total, counts = now + duration, 0, {}
            count = counts.get(client, 0)
            if total >= shared_limit or count >= per_client:
                return max(1, math.ceil(expires - now))
            counts[client] = count + 1
            self.windows[category] = expires, total + 1, counts
            return 0


def quota_category(method, path):
    if path == "/api/pyq/admin" or path.startswith("/api/pyq/admin/"):
        return "admin"
    if method != "POST":
        return None
    if re.fullmatch(r"/api/pyq/papers/\d+/analyze", path):
        return "analysis"
    return {"/ask": "ask", "/api/pyq/requests": "paper-request", "/api/pyq/submissions": "upload"}.get(path)


def trusted_write(request):
    if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        return False
    origins = {f"{request.url.scheme}://{request.url.netloc}"}
    public_origin = os.getenv("CAMPUS_ORACLE_PUBLIC_ORIGIN", "").strip().rstrip("/")
    if public_origin:
        origins.add(public_origin)
    origin = request.headers.get("origin")
    # CLI and other non-browser clients may omit the header and still use the API.
    return origin is None or origin in origins


class WebSecurity:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        path = scope["path"].rstrip("/") or "/"
        category = quota_category(request.method, path)

        async def secure_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "SAMEORIGIN")
                headers.setdefault("Referrer-Policy", "no-referrer")
                if path in UI_ROUTES:
                    headers["Content-Security-Policy"] = CSP
                if category in {"admin", "ask", "analysis"}:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        if request.method in WRITE_METHODS and not trusted_write(request):
            await JSONResponse({"detail": "Submit requests from the Campus Oracle page."}, status_code=403)(
                scope, receive, secure_headers)
            return
        if category:
            client = request.client.host if request.client else "unknown"
            retry = request.app.state.request_limits.retry_after(category, client)
            if retry:
                await JSONResponse({"detail": "Too many requests. Try again shortly."}, status_code=429,
                                   headers={"Retry-After": str(retry)})(scope, receive, secure_headers)
                return
        await self.app(scope, receive, secure_headers)
