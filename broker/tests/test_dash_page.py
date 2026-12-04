"""fleet-dash's page (ADR 0057): the static allow-list, the live page, and the snapshot: one file, no
network reference, data that cannot close its script element, a CSP that matches its inline code,
scene colours that hold 3:1 in both themes."""

import json
import re

import pytest
from fleet_broker.dash import page


def tiny_view(**kw):
    v = {
        "title": "b1", "caption": None, "live": False, "now": 100.0, "total": 1, "truncated": False,
        "states": {"queued": 0, "leased": 0, "done": 1, "dead": 0, "cancelled": 0},
        "jobs": [{"scene": "s1", "shot": 1, "state": "done", "worker": "GPU 1", "enqueued_at": 0.0,
                  "leased_at": 10.0, "done_at": 40.0, "stopped_at": None, "attempts": 1}],
        "workers": [{"name": "GPU 1", "done": 1, "median_seconds": 30.0, "failures": 0}],
        "headline": {"done": 1, "total": 1, "elapsed_seconds": None, "per_minute": 2.0,
                     "eta_seconds": None, "duration_seconds": 30.0},
    }  # fmt: skip
    v.update(kw)
    return v


def data_block(html: str) -> str:
    return re.search(
        r'<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL
    ).group(1)


def test_snapshot_is_self_contained():
    html = page.snapshot_page(tiny_view())
    bare = html.replace(
        "http://www.w3.org/2000/svg", ""
    )  # the SVG namespace is a name, not a fetch
    assert "http://" not in bare and "https://" not in bare
    assert not re.search(r"\b(?:src|href)\s*=", html)
    assert not re.search(r"url\((?!\"data:|#)", html)
    assert html.count('url("data:font/woff2;base64,') == 2


def test_data_block_round_trips_and_cannot_close_the_script():
    evil = "</script><script>alert(1)</script><!--"
    v = tiny_view(title="t", caption=evil)
    v["workers"][0]["name"] = evil
    html = page.snapshot_page(v)
    block = data_block(html)
    assert "</script" not in block.lower() and "<!--" not in block
    assert json.loads(block) == v


def test_title_is_escaped_once():
    html = page.snapshot_page(tiny_view(title="<b>x</b> & {{CSP}}"))
    assert "<title>&lt;b&gt;x&lt;/b&gt; &amp; {{CSP}}</title>" in html
    assert html.count("Content-Security-Policy") == 1


def test_csp_hashes_match_the_inline_script_and_style():
    html = page.snapshot_page(tiny_view())
    csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html).group(1)
    script = re.search(r"<script>(.*?)</script>", html, re.DOTALL).group(1)
    style = re.search(r"<style>(.*?)</style>", html, re.DOTALL).group(1)
    assert f"'{page.source_hash(script)}'" in csp and f"'{page.source_hash(style)}'" in csp
    assert "default-src 'none'" in csp and "connect-src 'none'" in csp
    assert html.index("Content-Security-Policy") < html.index("<style>")


def test_a_2000_job_batch_stays_under_2_mb():
    job = tiny_view()["jobs"][0]
    v = tiny_view(jobs=[{**job, "shot": n, "scene": f"ch9-s{n % 40:03d}"} for n in range(2000)])
    assert len(page.snapshot_page(v).encode("utf-8")) < 2_000_000


def test_live_page_links_only_allow_listed_assets_and_has_no_inline_code():
    html = page.live_page("b1")
    linked = re.findall(r'(?:src|href)="/static/([^"]+)"', html)
    assert linked and set(linked) <= set(page.ASSETS)
    assert 'data-mode="live"' in html
    assert not re.search(r"<script>|<style>", html)


def test_the_asset_allow_list():
    assert page.asset("dash.css").startswith(b"/*")
    for name in ("../view.py", "page.html", "fonts/LICENSE-fraunces.txt", "/etc/passwd"):
        with pytest.raises(KeyError):
            page.asset(name)


def _lum(hex_: str) -> float:
    def channel(i: int) -> float:
        c = int(hex_[i : i + 2], 16) / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5)


def _ratio(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})", block))


def test_scene_colours_hold_3_to_1_on_paper_and_raised_in_both_themes():
    css = page.asset("dash.css").decode("utf-8")
    light = _tokens(css.split(":root {", 1)[1].split("}", 1)[0])
    dark_media = css.split("@media (prefers-color-scheme: dark)", 1)[1]
    dark = _tokens(dark_media.split(":root {", 1)[1].split("}", 1)[0])
    for theme in (light, dark):
        scenes = [theme[f"scene-{i}"] for i in range(6)]
        for bg in (theme["paper"], theme["raised"]):
            assert all(_ratio(c, bg) >= 3.0 for c in scenes), (bg, scenes)
