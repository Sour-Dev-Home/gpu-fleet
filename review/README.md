# fleet-review

A local web app for correcting the description pipeline's guesses (scene borders, scene cards; later pass 1 and
pass 2). Every decision is one row in an append-only SQLite log on the data disk (ADR 0046). Runs on 127.0.0.1 only.

    uv run --project review fleet-review serve --data <footage folder>

See docs/runbook.md, "Reviewing scenes".
