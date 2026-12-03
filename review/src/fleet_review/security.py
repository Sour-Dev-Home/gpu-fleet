"""The app's security (spec section 2). Binding to 127.0.0.1 stops other machines, not other websites in the
maintainer's browser: those can send requests to localhost (CSRF), and DNS rebinding can make an attacker's page
same-origin. So: a random token per start, then an HttpOnly SameSite=Strict cookie; Host must be this app; an
Origin, when sent, must be this app; files are resolved inside --data only.
"""

import hmac
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, RedirectResponse

COOKIE = "review_token"


def check_bind(host: str) -> None:
    if host != "127.0.0.1":
        raise ValueError("fleet-review binds 127.0.0.1 only")


def inside(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise PermissionError(f"{path} is outside {root}")
    return resolved


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def install_guard(app: FastAPI, token: str, port: int) -> None:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in hosts:
            return PlainTextResponse("wrong Host header", status_code=403)  # DNS rebinding
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return PlainTextResponse("cross-origin request refused", status_code=403)  # CSRF
        if request.method == "GET" and request.url.path == "/" and "t" in request.query_params:
            if not _same(request.query_params["t"], token):
                return PlainTextResponse("wrong token", status_code=403)
            response = RedirectResponse(
                "/", status_code=303
            )  # drops the token from the address bar
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/")
            return response
        if not _same(request.cookies.get(COOKIE, ""), token):
            return PlainTextResponse("open the address fleet-review printed", status_code=403)
        return await call_next(request)
