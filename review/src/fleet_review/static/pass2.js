// The pass 2 page (spec 2026-12-04 section 8): three POSTs; the server validates with pass 2's own checks.
"use strict";
(function () {
  const root = document.querySelector("main [data-pass2]");
  if (!root) return;
  const url = `/api/scene/${root.dataset.pass2}/pass2v2`;
  const sections = [...root.querySelectorAll("section[data-id]")];
  const picked = name => (root.querySelector(`input[name="${CSS.escape(name)}"]:checked`) || {}).value;
  const send = async body => { try { await post(url, body); toast("Saved"); location.reload(); }
                               catch (e) { toast(String(e.message || e), true); } };
  document.getElementById("save-texts").addEventListener("click", () => send({ action: "texts", entries: sections.map(s => {
    const e = { id: s.dataset.id, brief: s.querySelector(".brief").value, full: s.querySelector(".full").value };
    const imp = picked(`imp-${s.dataset.id}`);
    if (imp) e.importance = imp;
    return e;
  }) }));
  document.getElementById("save-importance").addEventListener("click", () => send({ action: "importance",
    entries: Object.fromEntries(sections.filter(s => picked(`imp-${s.dataset.id}`)).map(s => [s.dataset.id, picked(`imp-${s.dataset.id}`)])) }));
  document.getElementById("save-verdicts").addEventListener("click", () => send({ action: "verdicts",
    entries: Object.fromEntries(sections.filter(s => picked(`ver-${s.dataset.id}`)).map(s => [s.dataset.id, picked(`ver-${s.dataset.id}`)])) }));
})();
