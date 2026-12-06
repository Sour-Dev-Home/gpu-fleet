// The run panels on a confirmed scene's borders page (ADR 0069): thin DOM wiring over run-plan.js. Run and Requeue
// are same-origin POSTs (post() in review.js; the cookie carries the session); the page polls GET /api/run/<scene>
// while a run goes and the page is visible. The server renders the panels with every value escaped.
"use strict";
function runs() {
  const sec = document.getElementById("runs");
  if (!sec) return;
  const panels = document.getElementById("run-panels"), status = document.getElementById("run-status");
  const scene = sec.dataset.scene, url = RunPlan.runUrl(scene);
  let view = RunPlan.view(), asked = 0, timer = null, failures = 0, stopped = false;
  view = { ...view, html: panels.innerHTML, status: status.textContent }; // what the server drew
  const later = wait => {
    clearTimeout(timer);
    timer = wait !== null && !stopped && !document.hidden ? setTimeout(poll, wait) : null;
  };
  const show = (seq, r) => {
    const got = RunPlan.accept(view, seq, r);
    if (got.stale) return;
    view = got.view;
    if (got.draw) {
      const had = RunPlan.buttonKey(document.activeElement?.closest?.("#run-panels button")?.dataset);
      panels.innerHTML = r.html;
      if (had) [...panels.querySelectorAll("button")].find(b => RunPlan.buttonKey(b.dataset) === had)?.focus();
    }
    if (got.say) status.textContent = r.status;
    later(RunPlan.nextPoll(r.runs));
  };
  const poll = () => {
    const seq = ++asked;
    fetch(url)
      .then(r => { if (!r.ok) { const e = new Error(String(r.status)); e.status = r.status; throw e; } return r.json(); })
      .then(r => { failures = 0; show(seq, r); })
      .catch(e => {
        const next = RunPlan.pollError(e.status ?? null, failures++);
        if (next.say) toast(next.say, true);
        if (next.wait === null) stopped = true;
        later(next.wait);
      });
  };
  sec.addEventListener("click", e => {
    const btn = e.target.closest("button");
    const req = btn && !btn.disabled ? RunPlan.request(scene, btn.dataset) : null;
    if (!req) return;
    btn.disabled = true; // one press, one POST; the answer redraws the panel
    const seq = ++asked;
    post(req.url, req.body)
      .then(r => { stopped = false; show(seq, r); if (req.body.job_id) toast("Requeued"); })
      .catch(err => { btn.disabled = false; toast(err.message, true); });
  });
  document.addEventListener("visibilitychange", () => {
    if (RunPlan.onVisibility(document.hidden) === "pause") { clearTimeout(timer); timer = null; }
    else if (!stopped) poll();
  });
  poll();
}
runs();
