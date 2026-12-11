# worker

Built in its phase: see docs/phases.md. Configuration is environment variables: `fleet_worker/cli.py` lists them.

## The pass1 runner (`FLEET_RUNNER=pass1`)

One job is one mp4 shot of game footage; the result is plain visual facts as one JSON document (Metaphor #1013).

- Install: `pip install "fleet-worker[pass1]"` (PyAV, which bundles FFmpeg; the Docker image and the Colab lock include it).
- Needs S3 mode (the clip arrives by presigned URL) and an Ollama at `FLEET_MODEL_URL` with the model pinned in
  `fleet_worker/models.lock` (name and full sha256 digest). A different build is refused at startup, with both digests.
- It samples 1 frame per 2 s of the shot (2 to 8), sends them in one `/api/chat` message with the JSON schema as the
  structured-output `format`, validates the answer against `fleet_worker/schemas/pass1-v2.json`, and allows one repair
  retry. The prompt is `fleet_worker/prompts/pass1-v2.txt`, built from the Metaphor audio description checklist (Q160).
- `prompt_version` `pass1-v2` covers the prompt, the schema and the sampling constants in `pass1.VERSIONS`: change any
  of them and it becomes `pass1-v3`. `pass1-v1` was the draft prompt in worker 0.0.3; this worker does not run it.
- The clip is written to a temp directory and deleted as soon as its frames are in memory, on success or failure.
  Frames are never stored or uploaded.
- Failures are reported to the broker (`POST /fail`: `bad_input`, `bad_output`, `model_error`, `oom`, `timeout`) with
  codes and counts only, never model text. An older broker without `/fail` answers 404: the worker logs it and the
  lease expires, as before.

`scripts/cut-clip.ps1` cuts a shot into clips (no audio, 720p, named by SHA-256, outside the repo).

## fleet-describe (maintainer side, ADR 0104)

`fleet-describe --data <footage> --scene ch1-s007 [--limit N]` writes a prose description of every shot piece to
`<scene>/describe/<shot>-<piece>.json`. Per piece it picks dense frames (`dense.pick`: about 4 per second, at most
16), and makes one isolated headless `claude -p --model sonnet` call that may only use the Read tool, on the
maintainer's Claude subscription. It never runs on fleet workers and needs `claude` on PATH.

- Resumable: a piece with a file of the same `describe-v1` version and input hash is skipped. A usage limit stops the
  run with exit code 3; run it again later. Exit 1 means some pieces failed (frames unread, empty or looping answer).
- Printed lines hold counts only, never the description. The outputs are derived text: keep them out of git.
