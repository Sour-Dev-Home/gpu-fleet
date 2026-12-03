# fleet-segment

Places scene borders in a long Metaphor video from the voice lines, the EVT timing and the picture, so the description pipeline gets one scene per span (ADR 0048). It reads the mod's script-table export and writes its outputs next to the footage.

Setup: `uv sync --extra transcribe`. All outputs stay in the footage folder.

## Commands

- `fleet-segment calibrate`: measures the voice delay from the confirmed scenes and writes `<chapter>\calibration.json`. Run it before the first `run`.
- `fleet-segment run`: writes `<chapter>\borders.json`; `--plot` also writes `<chapter>\alignment.svg` (no game text).
- `fleet-segment shots`: cuts each confirmed scene into shot clips (`<scene>\shots\<sha256>.mp4`) and writes
  `<scene>\manifest.tsv` (`shot piece start length file sha256`, shots from 1; ADR 0052). Reruns reuse clips; a changed
  confirmed window cuts the scene again. Takes `--data` and `--chapter`; `--scene <id>` (repeatable) limits the run.

`calibrate` and `run` take `--data <footage folder> --chapter ch1 --source <footage folder>\<video> --table <mod repo>\out\script-table`,
and optionally `--from <seconds>`, `--max-hours` (default 6) and `--model` (default `small`). Errors start with
`fleet-segment:`; exit code 2 means a fixable input problem. The full steps are in the runbook section "Segmenter: scene
borders for a chapter" (`docs/runbook.md`).
