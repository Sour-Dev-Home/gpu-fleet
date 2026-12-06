// The run panels on a confirmed scene's borders page (ADR 0069): thin DOM wiring over run-plan.js. Run and Requeue
// are same-origin POSTs (post() in review.js; the cookie carries the session); the page polls GET /api/run/<scene>
// while a run goes. The server renders the panels with every value escaped.
"use strict";
function runs() {
  const sec = document.getElementById("runs");
  if (!sec) return;
  const scene = sec.dataset.scene, url = RunPlan.runUrl(scene);
  let timer = null;
  const show = r => {
    sec.innerHTML = r.html;
    clearTimeout(timer);
    const wait = RunPlan.nextPoll(r.runs);
    if (wait !== null) timer = setTimeout(poll, wait);
  };
  const poll = () => fetch(url)
    .then(r => { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
    .then(show)
    .catch(e => {
      toast(`could not read the run: ${e.message}`, true);
      clearTimeout(timer);
      timer = setTimeout(poll, RunPlan.RETRY_MS);
    });
  sec.addEventListener("click", e => {
    const btn = e.target.closest("button");
    const req = btn && !btn.disabled ? RunPlan.request(scene, btn.dataset) : null;
    if (!req) return;
    btn.disabled = true; // one press, one POST; the answer redraws the panel
    post(req.url, req.body)
      .then(r => { show(r); if (req.body.job_id) toast("Requeued"); })
      .catch(err => { btn.disabled = false; toast(err.message, true); });
  });
  poll();
}
runs();
