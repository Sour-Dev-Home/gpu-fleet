"""fleet-dash's renderer (ADR 0057): no HTML parsing of data anywhere, the constants the spec fixes, and
the ids the template provides. Behaviour is checked in a real browser by broker/tools/dash-check.mjs."""

import re

from fleet_broker.dash import page

JS = page.asset("dash.js").decode("utf-8")


def test_dash_js_has_no_html_sinks():
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
    ):
        assert sink not in JS, sink


def test_the_spec_constants():
    assert "const POLL_MS = 5000;" in JS
    assert "const REPLAY_MS = 15000;" in JS
    assert "const ANNOUNCE_MS = 60000;" in JS


def test_local_failures_are_told_apart():
    assert "The local fleet-dash server did not answer." in JS  # network
    assert "open the address fleet-dash printed again" in JS  # 403: the cookie or key is gone
    assert "could not draw the data" in JS  # the answer came but drawing it threw


def test_every_id_the_script_uses_is_in_the_template():
    template = (page.STATIC / "page.html").read_text(encoding="utf-8")
    ids = set(re.findall(r'\$\("([a-z-]+)"\)', JS)) - {"data"}  # "data": page.snapshot_page adds it
    missing = {i for i in ids if f'id="{i}"' not in template}
    assert ids and not missing, missing
