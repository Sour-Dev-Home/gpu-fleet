// The bible page (spec 2026-12-04 section 3): every action is one POST; the server checks and logs it.
// post() (review.js) throws the server's sentence on a non-2xx answer, which toast() shows.
"use strict";
(function () {
  const table = document.querySelector("table.bible");
  if (!table) return;
  const url = `/api/chapter/${table.dataset.chapter}/bible`;
  const send = async body => { try { await post(url, body); location.reload(); } catch (e) { toast(String(e.message || e), true); } };
  table.addEventListener("click", e => {
    const row = e.target.closest("tr[data-id]");
    if (!row) return;
    const id = row.dataset.id;
    if (e.target.matches("button.save"))
      send({ action: "edit", id, label: row.querySelector(".label").value, full: row.querySelector(".full").value,
             speaker: row.querySelector(".speaker").value || null });
    else if (e.target.matches("button.merge")) {
      const keep = prompt(`Merge ${id} into which entity id?`);
      if (keep) send({ action: "merge", keep: keep.trim(), drop: id });
    } else if (e.target.matches("button.split")) {
      const scenes = prompt(`Move which scenes of ${id} to a new entity? (comma-separated scene ids)`);
      if (scenes) send({ action: "split", id, scenes: scenes.split(",").map(s => s.trim()).filter(Boolean) });
    }
  });
  document.getElementById("confirm").addEventListener("click", () => {
    const ack = document.getElementById("ack-skipped"); // present only when the draft skipped scenes
    send({ action: "confirm", ack_skipped: ack ? ack.checked : false });
  });
})();
