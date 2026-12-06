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

  root.RunPlan = { RUN_POLL_MS, RETRY_MS, RUN_WORDS, runUrl, nextPoll, request, dots };
})(globalThis);
