"""fleet-dash's page (ADR 0057): one HTML template for the live page and the snapshot, the allow-list of
static files the live server may serve, and the snapshot's inlining: styles, script and both fonts (as
data: URLs) inline under a CSP of sha256 hashes, and the view as a JSON block that cannot close its
<script> element. The template is filled in one pass, so a value is never scanned for more slots."""

import base64
import hashlib
import html
import json
import re
from importlib import resources

STATIC = resources.files("fleet_broker.dash") / "static"
ASSETS = {
    "dash.css": "text/css; charset=utf-8",
    "dash.js": "text/javascript; charset=utf-8",
    "fonts/fraunces-latin-full-normal.woff2": "font/woff2",
    "fonts/public-sans-latin-wght-normal.woff2": "font/woff2",
}
FONTS = tuple(name for name in ASSETS if name.startswith("fonts/"))
_SLOT = re.compile(r"\{\{([A-Z]+)\}\}")


def asset(name: str) -> bytes:
    if name not in ASSETS:
        raise KeyError(name)
    return STATIC.joinpath(*name.split("/")).read_bytes()


def json_for_html(obj) -> str:
    """JSON that is safe inside <script type="application/json">: no '<', '>' or '&' survives, so
    neither '</script' nor '<!--' can appear; JSON.parse reads the \\u escapes back."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def source_hash(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode(
        "ascii"
    )


def _fill(**slots: str) -> str:
    template = STATIC.joinpath("page.html").read_text(encoding="utf-8")
    return _SLOT.sub(lambda m: slots[m.group(1)], template)


def live_page(title: str) -> str:
    return _fill(
        MODE="live",
        TITLE=html.escape(title),
        CSP="",  # the live server sends its CSP as a header
        STYLE='<link rel="stylesheet" href="/static/dash.css">',
        DATA="",
        SCRIPT='<script src="/static/dash.js"></script>',
    )


def snapshot_page(v: dict) -> str:
    css = asset("dash.css").decode("utf-8")
    for name in FONTS:
        data = base64.b64encode(asset(name)).decode("ascii")
        css = css.replace(f'url("{name}")', f'url("data:font/woff2;base64,{data}")')
    js = asset("dash.js").decode("utf-8")
    if "</style" in css.lower() or "</script" in js.lower():
        raise ValueError("an inlined asset would close its own element")
    csp = (
        "default-src 'none'; "
        f"style-src '{source_hash(css)}'; "
        "font-src data:; "
        f"script-src '{source_hash(js)}'; "
        "img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'"
    )
    return _fill(
        MODE="snapshot",
        TITLE=html.escape(v["title"]),
        CSP=f'<meta http-equiv="Content-Security-Policy" content="{csp}">',
        STYLE=f"<style>{css}</style>",
        DATA=f'<script type="application/json" id="data">{json_for_html(v)}</script>',
        SCRIPT=f"<script>{js}</script>",
    )
