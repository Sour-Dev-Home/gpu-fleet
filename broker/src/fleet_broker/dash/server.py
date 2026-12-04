"""fleet-dash serve's local web server (ADR 0057). It holds the viewer token (in the poller's fetch);
the browser gets only the trimmed view.

The guard is fleet-review's (review/src/fleet_review/security.py), copied, not imported: the broker
package must not depend on fleet-review. Binding to 127.0.0.1 stops other machines, not other websites
in the same browser (CSRF) or DNS rebinding, so: a random key per run in the printed address, swapped
for an HttpOnly SameSite=Strict cookie; Host must be this server; an Origin, when sent, must be too."""

import hmac
import time

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response

from .. import timeline
from . import page, view
from .poller import Poller

HOST = "127.0.0.1"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
HEADERS = {
    "Content-Security-Policy": CSP,
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def cookie_name(port: int) -> str:
    """Cookies are shared across ports on one host, so each instance gets its own name; a second
    fleet-dash would otherwise overwrite the first one's key."""
    return f"dash_key_{port}"


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def view_now(detail: dict | None, good_at: float | None, now: float) -> float:
    """The broker's clock: its `as_of` plus the time since that poll, so a PC clock that is off from
    the broker's neither hides new bars nor stretches running ones."""
    as_of = detail.get("as_of") if isinstance(detail, dict) else None
    if good_at is None or not timeline._num(as_of):
        return now
    return as_of + max(0.0, now - good_at)


def create_app(
    poller: Poller, key: str, port: int, *, labels: dict[str, str], clock=time.time
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}
    cookie = cookie_name(port)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in hosts:
            return PlainTextResponse("wrong Host header", status_code=403)  # DNS rebinding
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return PlainTextResponse("cross-origin request refused", status_code=403)  # CSRF
        if request.method == "GET" and request.url.path == "/" and "t" in request.query_params:
            if not _same(request.query_params["t"], key):
                return PlainTextResponse("wrong key", status_code=403)
            response = RedirectResponse("/", status_code=303)  # drops the key from the address bar
            response.set_cookie(cookie, key, httponly=True, samesite="strict", path="/")
            return response
        if not _same(request.cookies.get(cookie, ""), key):
            return PlainTextResponse("open the address fleet-dash printed", status_code=403)
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.get("/")
    def index() -> HTMLResponse:
        return HTMLResponse(page.live_page(poller.batch))

    @app.get("/data")
    def data() -> dict:
        detail, tl, good_at, error = poller.latest()
        now = clock()
        age = None if good_at is None else round(max(0.0, now - good_at), 1)
        poll = {"error": error, "age_seconds": age}
        if tl is None:
            return {"view": None, "poll": poll}
        trimmed = view.trim(detail, tl, view_now(detail, good_at, now), labels=labels, live=True)
        return {"view": trimmed, "poll": poll}

    @app.get("/static/{name:path}")
    def static(name: str) -> Response:
        try:
            body = page.asset(name)
        except KeyError:
            return PlainTextResponse("not found", status_code=404)
        return Response(body, media_type=page.ASSETS[name])

    return app
