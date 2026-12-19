# Architecture decision records

One short file per decision: what was decided, why, and what it costs. Numbered in order and never
renumbered. A changed decision gets a new ADR that supersedes the old one, and the old one's status is
updated to point to it.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-record-decisions.md) | Record architecture decisions as ADRs | Accepted |
| [0002](0002-pull-based-broker.md) | Pull-based broker; workers never hold cloud keys | Accepted |
| [0003](0003-content-addressed-results.md) | Content-addressed, idempotent results | Accepted |
| [0004](0004-lease-durations-and-clocks.md) | Leases carry durations; worker clock; renew at 2/3 of TTL | Accepted |
| [0005](0005-sqlite-job-store.md) | SQLite job store for the local phases; atomic claim | Superseded by 0020 |
| [0006](0006-lease-lifecycle.md) | Token is ownership; lazy expiry; dead letters; idempotent complete | Accepted |
| [0007](0007-http-contract-and-auth.md) | HTTP status-code contract; interim bearer-token auth | Accepted |
| [0008](0008-short-polling-with-backoff.md) | Short polling with exponential backoff and jitter | Accepted |
| [0009](0009-ci-supply-chain.md) | CI supply chain: SHA-pinned actions, Dependabot cooldown | Accepted |
| [0010](0010-worker-failure-handling.md) | Worker failure handling; invalid output is never stored | Accepted |
| [0011](0011-broker-auth-hardening.md) | Admin and worker tokens; strict inputs; no public API docs | Accepted |
| [0012](0012-context-hash-in-result-key.md) | Context hash in the result key; add-only schema migrations | Accepted |
| [0013](0013-dev-tooling-scripts.md) | Repo scripts for checking, shipping and mutation testing | Accepted |
| [0014](0014-container-images-and-compose.md) | Container images and Compose; model server outside the worker; background heartbeat | Accepted |
| [0015](0015-data-class-clearance-capabilities.md) | Data class, clearance and capabilities decide which worker may lease a job | Accepted (phase 3, step 1) |
| [0016](0016-sqlite-busy-handling.md) | SQLite busy handling: WAL, 503 with Retry-After, client retries | Accepted; SQLite parts superseded by 0020 |
| [0017](0017-terraform-aws-layout-and-state.md) | Terraform for AWS: two stacks, S3 state with native locking, keyless sign-in | Accepted |
| [0018](0018-observability-opentelemetry.md) | Observability with OpenTelemetry: metrics, logs and traces | Accepted (phase 3b) |
| [0019](0019-public-broker-on-cloud-run.md) | Public broker on Cloud Run: app tokens, keyless AWS access, phase 4 order | Accepted (phase 4) |
| [0020](0020-postgres-job-store.md) | PostgreSQL job store: pool, SKIP LOCKED claim, advisory-locked migrations, 503 on connection errors | Accepted (phase 4, step 2) |
| [0021](0021-cloud-run-and-cloud-sql-deployment.md) | Cloud Run and Cloud SQL deployment: sidecar proxy with IAM login, public IP with connectors required, no stored secrets | Accepted (phase 4, step 4) |
| [0022](0022-container-hardening-and-pinned-ci-tools.md) | Read-only, capability-free Compose containers; SHA-pinned hooks; hash-pinned CI tools; enqueue transport guard | Accepted (maintainer, 2026-11-25, Q67) |
| [0023](0023-broker-verifies-result-keys.md) | The broker recomputes the result key and answers 422 to a mismatch; worker maps it to ResultRejected | Accepted (maintainer, 2026-11-25, Q66) |
| [0024](0024-budget-kill-switch.md) | Budget kill switch: at 100% of $20, a private Cloud Run service removes public access to the broker | Accepted (maintainer, 2026-11-25, Q70-Q73) |
| [0025](0025-presigned-urls-and-aws-federation.md) | Presigned S3 URLs for inputs and results; the broker reaches AWS by web identity federation; /complete HEADs the stored result | Accepted (maintainer, 2026-11-25, Q74-Q80) |
| [0026](0026-telemetry-signals.md) | Telemetry signals: `fleet.jobs.unclaimable` and its alert, `POST /jobs/{id}/cancel`, the worker's start line, install ID and metrics | Accepted (maintainer, 2026-11-26, Q84-Q87) |
| [0027](0027-telemetry-destination.md) | Telemetry destination: Grafana Cloud Free over OTLP, one write-only token per source, a Scheduler-driven flush under request-based billing | Accepted (maintainer, 2026-11-26, Q88-Q92) |
| [0028](0028-phase4-security-review.md) | Phase 4 security review: a flood alert trips the kill switch, a data-plane lock on the results bucket, small fixes | Accepted (Q93-Q95) |
| [0029](0029-named-worker-tokens.md) | Named worker tokens: a hashed registry, one clearance per token, `token=<name>` in telemetry; the health route is `/health` (Q106) | Accepted (maintainer, 2026-11-28, Q102, Q106); amendment accepted 2026-11-29 (revocation = out-of-band roll, then plan) |
| [0030](0030-colab-notebook-workers.md) | Colab notebook workers: Colab only with a unit balance, attended batches, a hashed release wheel, pinned Ollama, `--idle-exit` and `--stop-claiming-after` | Accepted (maintainer, 2026-11-28, Q96-Q101, Q103-Q105) |
| [0031](0031-fleet-enqueue-upload-inputs.md) | `fleet-enqueue --upload-inputs`: upload before register, fail closed, HEAD-skip, the caller's own credentials | Accepted (maintainer, 2026-11-29); amendment accepted 2026-11-29 (`aws login` needs `botocore[crt]`) |
| [0032](0032-live-stack-flags-in-one-wrapper.md) | The live stack's flags live in one wrapper (`scripts/tf-fleet.ps1`); a bare plan plans a teardown | Accepted (maintainer, 2026-11-29) |
| [0033](0033-cloud-run-job-backend.md) | A Cloud Run job backend: `open` only, started by hand, three exits, CPU first until L4 quota exists; the kill switch stops it through the worker's 403 exit | Accepted (maintainer, 2026-11-29, Q107-Q114) |
| [0034](0034-kubernetes-workers-scaled-by-keda.md) | Kubernetes workers scaled by KEDA: pods use the cloud broker with named tokens; `GET /queue` behind a read-only `scaler` registry token; ScaledJob; GKE Autopilot per session | Accepted (maintainer, 2026-11-29, Q115-Q119) |
| [0035](0035-gke-autopilot-per-session.md) | GKE Autopilot per session: its own stack and state, Stable channel, DNS-only control plane, keyless workers | Accepted (maintainer, 2026-11-29, Q120-Q121) |
| [0036](0036-homelab-workers-on-proxmox.md) | Homelab workers on Proxmox: Terraform over the API with a least-privilege token, static addresses, Ansible configures | Accepted (maintainer, 2026-11-30, Q123-Q135) |
| [0037](0037-ansible-converge-test-in-ci.md) | The Ansible playbook is converged twice in CI against a Debian 13 systemd container: failed=0, then changed=0, worker stays up | Accepted |
| [0038](0038-batches-and-progress-view.md) | Batches and a read-only progress view: a `batch` label, `leased_by`/`done_by` from the token name, a `viewer` role for `GET /batches`, `fleet-progress`; no `/fail` yet | Accepted |
| [0039](0039-pass-1-footage-jobs.md) | Pass 1 footage jobs: `POST /fail` and `last_error`, `scene`/`shot`, `fleet-enqueue --files`, footage inputs expire after 14 days, footage only to `pc` and `colab2`, the pass1-v1 schema, frame sampling and model pin, trial plan | Accepted |
| [0040](0040-final-pass-1-prompt.md) | The final pass 1 prompt is `pass1-v2` (v1, the draft in worker 0.0.3, is no longer run), built from the Metaphor checklist; identity by visible traits only | Accepted |
| [0041](0041-job-timeline.md) | The broker records `leased_at` (latest lease start), a `fleet.job.service_time` histogram by worker token, and serves `GET /batches/{batch}/timeline` to viewers | Accepted |
| [0042](0042-pass-1-instruct-model.md) | Pass 1 runs on `qwen3-vl:8b-instruct`, and the worker refuses a model whose card lists `thinking` | Accepted |
| [0043](0043-broker-role-signs-footage.md) | The cloud broker's AWS role also signs `footage` links (not `derived`); supersedes the footage half of Q82 | Accepted |
| [0044](0044-contributor-mode.md) | Contributor mode: invite files, a Windows PowerShell installer with a private pinned Ollama, `max_leases` and buckets per token, a failure breaker in the worker; quarantine deferred with triggers | Accepted (Q168) |
| [0045](0045-pin-the-worker-registry-version.md) | The live stack pins the worker registry's Secret Manager version in `tf-fleet.ps1`; invites and revocations are a reviewed plan, not a gcloud roll; supersedes 0029's amendment | Accepted |
| [0046](0046-local-review-app-and-corrections-log.md) | A localhost review app (`review/`, FastAPI) with an append-only SQLite corrections log; data stays off the repo | Accepted |
| [0047](0047-review-app-look-demo-and-browser-check.md) | The review app's look (portfolio tokens, Night film palette, bundled fonts), a synthetic `fleet-review demo`, and a headless-Edge browser check | Accepted (form-control borders amended by 0089) |
| [0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md) | The segmenter: voice anchors place scenes, EVT timing predicts starts, the picture snaps borders; chapter 1 first | Accepted |
| [0049](0049-adr-trade-offs-and-decision-map.md) | Every ADR carries a Trade-offs table; the decision map is generated from the ADRs | Accepted |
| [0050](0050-review-staleness-from-border-fields.md) | A scene is stale only when its border fields (scene, event, kind, start, end) change, not its explanation text; amends 0046 | Accepted |
| [0051](0051-chapter-view-and-script-table-contract.md) | A chapter view in fleet-review (strip, acceptance row, alignment plot), `heard.json` and `report.json` from the segmenter, and the script table as the per-game contract | Accepted |
| [0052](0052-chapter-to-pass1-shots-enqueue-results.md) | From confirmed borders to local pass 1 results: `fleet-segment shots` (1-based shots, manifest), `fleet-enqueue --manifest`, `fleet-results fetch` | Accepted |
| [0053](0053-pass2-scene-summary-and-line-descriptions.md) | Pass 2: a scene summary and per-line descriptions joined by code, one local model call per scene, maintainer-confirmed names, `scene-card.json` for the mod | Partly superseded by 0067 |
| [0054](0054-listening-room.md) | A listening room in fleet-review: a scene's recording plus the mod's speech, simulated from a cited player model; pacing modes, overlap strip, hand drafts, a measured speech rate | Accepted |
| [0055](0055-pass2-rules-shared-with-the-listening-room.md) | Pass 2's rules in fleet-review first (Python and the JS join), pinned by shared golden files; the contract pass 2 finds (config keys, golden shapes, `occurrence`, `names.json`, `based_on`); the room's readings of the specs | Accepted |
| [0056](0056-review-chapter-proxy.md) | fleet-review cuts scene previews from a per-chapter 540p proxy by stream copy (0.06 s), built in the background at `serve` start; amends 0046 | Accepted |
| [0057](0057-fleet-dash-live-page-and-snapshot.md) | fleet-dash: a local live batch page and a static portfolio snapshot from one renderer; token stays local, allow-listed fields | Accepted |
| [0058](0058-registry-script.md) | `scripts/registry.ps1`: add or remove worker tokens from the served registry version, refuse any plan that changes more than the registry version, never apply | Accepted |
| [0059](0059-pc-worker-at-logon.md) | The PC worker starts at logon: a per-user Scheduled Task (interactive token, no admin, no stored password), no idle exit, the vault password typed in the window if the vault is locked | Superseded by 0063 |
| [0060](0060-review-backups-restic-tank-gcs.md) | Review backups: restic encrypted on the PC to an SFTP-only LXC on the homelab pool (the video once, to the pool only), and the small files to a private GCS bucket; weekly task and an export hook | Accepted |
| [0061](0061-alerts-reach-the-maintainer.md) | Alerts email the maintainer: Cloud Monitoring uptime, 5xx and Cloud SQL alerts plus a Grafana contact point and policy (address from the environment, never committed); the uptime check is authenticated and accepts only 2xx | Accepted |
| [0062](0062-keep-aws-on-the-paid-plan.md) | Keep AWS (state, results, federation): upgrade to the paid plan in early January 2027 with a $5 budget alarm; GCS move rejected | Accepted |
| [0063](0063-pc-worker-on-demand.md) | The PC worker runs on demand: the logon task stays installed but disabled, turned on for a test or a batch, because the PC's compute is needed for other work | Accepted |
| [0064](0064-aws-stack-wrapper.md) | The AWS stack runs through `scripts/tf-aws.ps1` (its three vault secrets, `-input=false`), sharing tf-fleet's apply gates in `scripts/tf-wrapper.ps1` | Accepted |
| [0066](0066-first-release-meets-the-north-star.md) | The first release meets the north star (research 2026-12-04): a fixed per-scene-type checklist, essential descriptions automatic at a held box, blind testers' sign-off in a private alpha | Accepted |
| [0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md) | Pass 2 v2: typed entries per moment (orientation, box, silent, choice, card, recap), dialogue as input never copied, a model-proposed `importance` confirmed until agreement is measured, a maintainer-confirmed chapter story bible, the model chosen by a blind spike off the PC; partly supersedes 0053 and 0046's hand-described movies | Accepted |
| [0068](0068-pass2-model-8b-provisional.md) | Pass 2 v2 runs on the 8B model (pinned digest, `num_ctx` 16384), provisionally until the 8B-vs-30B spike is run | Accepted |
| [0069](0069-runner-broker-signed-admin-transfers.md) | Run jobs from fleet-review: two admin-only broker routes sign uploads and result downloads (no AWS login on the PC), the admin token read live from Secret Manager, a per-job-type step runner with pass 1 wired | Accepted |
| [0070](0070-names-page-game-wide-reveals.md) | The names page: one game-wide record of when the player first knows each name, chapter `names.json` files generated from it; roles not guarded | Accepted (guard scope superseded by 0085; undecided-row saves amended by 0087) |
| [0071](0071-thinking-capable-models-pass-a-think-off-probe.md) | A model that lists `thinking` passes the startup check if a short `think: false` probe answers without reasoning (hybrid `qwen3:14b` yes, Thinking-only `qwen3-vl:8b` no); supersedes 0042's refusal rule | Accepted |
| [0072](0072-speaker-first-story-bible.md) | The story bible takes its cast from the script's speakers and its shots from line timing; the model only picks the person per shot and describes; silent people and places stay with pass 2; supersedes 0067's model-proposed rolling bible | Accepted |
| [0073](0073-bible-scored-against-the-maintainers-confirmed-bible.md) | Bible changes are scored against the maintainer's confirmed `bible.json` (`fleet-pass2 bible-score`: tp/fp/fn per speaker over candidate shots); a change is kept only on an equal or better score | Accepted |
| [0074](0074-bible-picks-the-speaker-from-the-frames.md) | The bible's pick step sends one mid-line frame per candidate to a vision model (local, never stored); prompt `bible-sf5`; approved 2026-12-05 | Accepted |
| [0075](0075-confirmed-cast-carries-across-chapters.md) | A speaker confirmed in an earlier chapter keeps its description and joins `others` in later chapters; only its shots are re-picked | Accepted |
| [0076](0076-game-event-data-as-bible-ground-truth.md) | Investigate the game's event scripts for actors on stage or camera targets; if present, filter candidates and pre-pick by them. Amended: a lore glossary of look-alike groups as input, and labels from unique details | Accepted |
| [0077](0077-pass1-marks-who-is-speaking.md) | Pass 1's people gain `speaking: yes/no/unclear`, shipped with the next pass 1 re-run only | Rejected |
| [0078](0078-two-models-agree-or-the-reviewer-decides.md) | A second model marks each pick agreed or disputed; the page sorts disputed speakers first; agreement never confirms | Rejected |
| [0079](0079-image-embeddings-match-people-across-shots.md) | Person crops and image embeddings decide "same person across shots"; the model only describes | Rejected |
| [0080](0080-reviewer-places-speakers-code-cannot-locate.md) | A speaker code cannot locate gets a "place me" card: the reviewer clicks them once, the model only describes the crop | Accepted |
| [0081](0081-character-names-may-be-committed.md) | Character names may be committed; dialogue, script-table text and derived output still may not | Accepted |
| [0082](0082-pass2-model-url-local-hosts-only.md) | Pass 2 sends frames and dialogue only to a local model host unless `--allow-remote-model` | Accepted |
| [0083](0083-one-page-frame-review-where-heard.md) | One page frame for the review app (header with status and one primary action, work area, a rail with To do); texts are marked reviewed in the listening room; `S`/`E` set borders | Accepted (narrow-screen order superseded by 0084) |
| [0084](0084-narrow-screens-work-first.md) | On narrow screens the work comes first and the rail below | Accepted |
| [0085](0085-guard-every-unrevealed-name-in-every-chapter.md) | Every chapter's names view guards every name not yet revealed by that chapter, not only those who talk or are named there | Accepted (amendment 2026-12-08, Accepted 2026-12-09: a token speaker's stand-in, "the protagonist", is not a guarded name) |
| [0086](0086-exact-case-names-for-ordinary-words.md) | A name that is also an ordinary word ("More") can be marked on the names page so it matches only its exact spelling | Accepted |
| [0087](0087-save-undecided-names-and-a-strict-finder.md) | An undecided name saves its box, forms and exact-case box without a decision; the moment finder offers a marked name only where it is said as a name | Accepted (the "Save, decide later" button replaced by 0088) |
| [0088](0088-names-page-guided-card.md) | The names page asks one question at a time for the next name in a card above a table of every name; a name can wait for later lines | Accepted |
| [0089](0089-form-control-edges-meet-3-to-1.md) | Form-control borders get their own token, `--field-edge`, at 3:1 or better on both backgrounds in both themes; dividers stay on `--rule-soft` (amends the look of 0047) | Accepted |
| [0090](0090-leftover-clips-cover-the-whole-chapter.md) | Time covered by no scene (2 s or longer) is computed live and queued as a leftover clip, which joins the scene before or after, becomes a new scene or is skipped, until the chapter is fully covered | Accepted |
| [0091](0091-fleet-review-design-system-inventory-and-rules.md) | One canonical component set for the review app, one meaning per colour (`--accent` = act here), a demo-only `/styleguide` inventory page, a `fleet-design` skill with the maintainer's rules, and a browser check that fails on drift (amends the look of 0047) | Accepted |
| [0092](0092-queue-one-card-in-dependency-order-and-bible-one-character.md) | The review queue shows one card at a time in dependency order (disagree, borders, leftovers, describe; chapter order inside each); the story bible shows one character at a time with Keep \| Drop tiles (amends the queue order of 0046 and 0069 and the canonical set of 0091) | Accepted |
| [0093](0093-listen-script-view-pass2-one-text-and-page-fixes.md) | The listening room becomes a script beside a sticky player and marks texts reviewed only after all are heard; pass 2 shows one text at a time with one atomic Save review; borders, names, history and the chapter page move to the design system; a revert can be undone (amends 0046, 0051, 0054, 0083, 0088) | Accepted |
| [0094](0094-blender-render-jobs-and-multi-kind-workers.md) | Blender render jobs (`blender-v1`, `open`, frame-range chunks) on the maintainer's machines; the worker downloads a pinned Blender 5.2 LTS; one worker offers several job kinds; no broker service code change | Accepted |
| [0095](0095-worker-updates-from-a-broker-announced-release.md) | Installed workers update on start to the release the broker announces (version + app-bundle sha256 from a reviewed Terraform variable, bytes from this repo's GitHub releases), keep two versions and fall back; `FLEET_RUNNER=auto` offers every job kind a worker can set up | Proposed |
| [0096](0096-pass2-tells-the-model-its-caps-and-length-is-soft.md) | Pass 2 (prompt pass2-v3) tells the model each entry's caps and a word budget, repairs with the problem messages, and writes a scene whose only problem is length with an `over-cap` flag the reviewer resolves; orientation brief cap 160, box full cap 260; amendment (2026-12-09): the one repair keeps the entries with no hard problem and re-asks only the failed ones, and its note quotes a copied script run to the model only; amendment 2 (2026-12-09): code swaps a brief longer than its full, and one targeted ask follows for asked entries the repair left out | Accepted |
| [0097](0097-bible-appearances-spoken-and-seen.md) | A bible appearance is `spoken` (the character's own lines) or `seen` (the game's event data places them in the shot); code suggests `seen` shots, the reviewer confirms them on the bible page, and pass 2 names a seen character without giving them a line | Accepted |
| [0098](0098-pass2-larger-context-tier-for-big-scenes.md) | A pass 2 scene too big for its version's pinned `num_ctx` is asked at `MAX_NUM_CTX` 32768 instead of skipped; every other scene keeps the pinned size; the run log records the size | Accepted |
| [0099](0099-pass2-splits-a-scene-too-big-for-one-call.md) | A pass 2 scene too big for one call is cut between shot-tied entries into windows that see the dialogue up to their end; `card` (and `orientation`) in an opening call before window 1 with the opening shots and no dialogue (amendment), `recap` in its own last call reading every other call's entries; scenes that fit are unchanged | Accepted |
| [0100](0100-scene-editor-and-hand-made-pass2.md) | A scene editor makes any movie scene by hand from the model's draft (written or failed) or blank, with live checks, problems first and a span player; a hand-made `pass2.json` is never overwritten by pass 2 | Accepted |
| [0101](0101-compact-pinned-player-on-narrow-screens.md) | Under 62rem a page with a player pins a compact player to the top (amends 0091) | Accepted |
| [0102](0102-flag-a-stale-hand-made-pass2.md) | Use records a hash of the scene's skeleton and checks in a hand-made `pass2.json`; the queue flags the scene when today's differs (amends 0100) | Accepted |
| [0103](0103-gemini-once-for-a-reference.md) | Gemini on Vertex AI runs once before the credits expire (2026-12-25) to build a chapter 1 reference and a larger answer key; the pipeline stays local | Accepted |
| [0104](0104-shot-descriptions-by-sonnet-through-claude-code.md) | Shot descriptions by Sonnet through Claude Code on the subscription, from dense frames, one isolated call per piece | Accepted |
| [0105](0105-pass2-v6-entry-descriptions-hidden-dialogue-entry-retries.md) | Pass 2 v6: each entry carries its own shots' descriptions, dialogue words are hidden, and a window retries single entries | Accepted |
| [0106](0106-pass2-written-by-sonnet-through-claude-code.md) | Pass 2 is written by Sonnet through Claude Code, one call per scene; a scene's derived text goes to Anthropic, game lines filtered out | Accepted |
| [0107](0107-pass2-page-video-beside-the-text-and-draft-saves.md) | The pass 2 page: the video beside the text, unfinished work saved as a draft, a verdict only on sampled texts | Accepted |
| [0108](0108-ci-pins-terraform-and-its-providers.md) | CI runs one named Terraform and only providers a committed lock file names; a failed `init` stops the step | Accepted |
| [0109](0109-a-new-chapter-borrows-calibration-and-places-script-only-scenes.md) | A new chapter borrows the nearest chapter's calibration and says so; scenes with lines but no event file are placed by voice | Accepted |
| [0110](0110-a-chapter-runs-from-fleet-review-one-step-at-a-time.md) | A chapter runs from fleet-review, video to export: nine fixed steps, one at a time, with progress read from files and one line per item | Accepted |
| [0111](0111-claude-usage-rings-on-the-pipeline-page.md) | The Pipeline page shows a step's Claude tokens and the 5-hour and weekly windows as small rings, only on describe and pass 2 (amends 0091 and 0110) | Accepted |
| [0112](0112-claude-suggests-who-is-in-a-movie-scene.md) | Claude matches the cast with each movie scene's shot descriptions, as suggestions the reviewer answers on the cast page (amends 0097, 0106 and 0110) | Accepted |
| [0113](0113-the-export-writes-a-folder-the-mod-can-read.md) | The export also writes `<chapter>/scene-cards/<event>/`, named and typed the way the mod reads it (amends 0067) | Accepted |
| [0114](0114-pass2-v7-movie-cues-are-full-sentences-and-a-cue-too-small-for-one-joins-its-neighbour.md) | Pass 2 v7: a movie cue is one full sentence, and a cue too small for one joins the nearest cue with room (amends 0105 and 0113) | Partly superseded by 0115 |
| [0115](0115-pass2-v8-movie-cues-at-their-shot-one-per-moment-setup-only-cards.md) | Pass 2 v8: a movie cue sits at its shot, one cue per moment with no gap limit, and the card is the setup only (supersedes 0114 in part; amends 0113) | Accepted |
| [0116](0116-a-scene-with-open-on-screen-answers-is-flagged-and-not-exported.md) | A scene whose cast has open on-screen answers is flagged and not exported (amends 0112 and 0113) | Accepted |
| [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md) | Claude agent briefs run as fleet jobs on the maintainer's other machines: an `agent-brief` job type, headless auto mode with the project's own config, serial groups, local builds rebuilt from git | Accepted |
| [0118](0118-a-worker-token-is-made-on-its-own-machine.md) | A worker token can be made on its own machine; `registry.ps1 add -Sha256` registers only its hash (amends 0058) | Accepted |

The decisions by theme, with the reasoning in short form, are in [docs/decisions.md](../decisions.md).

Template: Status, Date, Context, Decision, Consequences, Trade-offs (a table: Chosen, Rejected, What we give up,
Revisit when), Alternatives considered. Keep each one to a page. The decision map (`docs/decision-map.html`) is
generated from these files on demand and is not committed (`uv run --no-project python scripts/decision_map.py`).
