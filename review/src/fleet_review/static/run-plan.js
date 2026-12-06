// The run panel's and the chapter dots' choices (ADR 0069; ruling C8), pure over the answers of GET /api/run/<scene>
// and GET /api/chapter/<chapter>/runs; run-panel.js and chapter.js do the DOM, review/tools/js-check.mjs tests these
// in Node. No token is here: the page talks to fleet-review only and its POSTs carry the session cookie.
"use strict";
(function (root) {
  const RUN_POLL_MS = 2000; // while a run goes
  const RETRY_MS = RUN_POLL_MS * 5; // after a failed poll
  const RUN_WORDS = { none: "not run", running: "running", done: "done", failed: "failed" };

  const runUrl = scene => `/api/run/${encodeURIComponent(scene)}`;

  // When to poll again: soon while any job type runs on the scene, never once every run has ended.
  const nextPoll = runs => (runs || []).some(r => r.state === "running") ? RUN_POLL_MS : null;

  // A click on the panel as the POST it makes: a Run button (data-run) or a dead job's Requeue (data-requeue,
  // data-type). Anything else in the panel makes none.
  function request(scene, ds) {
    const url = runUrl(scene);
    if (ds && typeof ds.run === "string" && ds.run) return { url, body: { type: ds.run } };
    if (ds && typeof ds.requeue === "string" && ds.requeue && typeof ds.type === "string")
      return { url: `${url}/requeue`, body: { type: ds.type, job_id: ds.requeue } };
    return null;
  }

  // The chapter strip's dots for one scene: one per job type, in the registry's order, its state and its tooltip.
  function dots(runs, scene) {
    const mine = (runs && runs.scenes && runs.scenes[scene]) || {};
    return ((runs && runs.types) || []).map((t, k) => {
      const state = Object.hasOwn(RUN_WORDS, mine[t.name]) ? mine[t.name] : "none";
      return { k, state, cls: `run-dot ${state}`, title: `${t.label}: ${RUN_WORDS[state]}` };
    });
  }

  // What the panel does with an answer numbered `seq` in the order it was asked. A POST's answer (Run, Requeue) is
  // the server's word after the change, so it always applies; `issued` is the highest number asked so far when it
  // arrives, and every GET asked before then may have been served before the change, so it is dropped (m1, m-c: a
  // slow GET must not draw "not run" over a run just started). A GET applies when no newer answer has. The panels
  // are redrawn only when their HTML changed and the live status line rewritten only when its words did (I2).
  // A dropped answer schedules nothing; the applied answer before it already did, so polling never stops here.
  const view = () => ({ seq: -1, html: null, status: null });
  function accept(v, seq, answer, issued = null) {
    const post = issued !== null;
    if (!post && seq < v.seq) return { view: v, draw: false, say: false, stale: true };
    const draw = answer.html !== v.html, say = answer.status !== v.status;
    const next = post ? Math.max(v.seq, issued + 1) : seq;
    return { view: { seq: next, html: answer.html, status: answer.status }, draw, say, stale: false };
  }

  // A failed poll (`status` is the HTTP status, null for a network error; `failures` the ones in a row before it):
  // 403 (a restarted fleet-review: a new session) or 404 stop with one message; others back off and say so once.
  function pollError(status, failures) {
    if (status === 403 || status === 404)
      return { wait: null, say: `could not read the run (${status}): reload the page` };
    return { wait: RETRY_MS, say: failures === 0 ? "could not read the run: trying again" : null };
  }

  const onVisibility = hidden => hidden ? "pause" : "poll";

  // A button's identity across redraws, from its data attributes.
  function buttonKey(ds) {
    if (ds && ds.run) return `run:${ds.run}`;
    if (ds && ds.requeue && ds.type) return `requeue:${ds.type}:${ds.requeue}`;
    return null;
  }

  root.RunPlan = { RUN_POLL_MS, RETRY_MS, RUN_WORDS, runUrl, nextPoll, request, dots, view, accept, pollError,
    onVisibility, buttonKey };
})(globalThis);
