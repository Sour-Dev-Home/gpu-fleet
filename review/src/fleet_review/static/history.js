// History (ADR 0093): Revert acts, then confirms. The tables redraw from a fresh GET (no reload), the toast says which
// value is back (the server wrote it on the button) and carries Undo: POST /api/correction/{id}/undo, a copy of the
// reverted row. Record ids show only while "Show record ids" is ticked; a view setting, not remembered.
"use strict";
(function () {
  const tables = document.getElementById("history-tables");
  if (!tables) return;
  async function redraw(target) {
    const r = await fetch(location.pathname, { cache: "no-store" });
    if (!r.ok) throw new Error("The table could not be refreshed: reload the page.");
    const fresh = new DOMParser().parseFromString(await r.text(), "text/html").getElementById("history-tables");
    if (fresh) tables.replaceChildren(...fresh.childNodes);
    // the clicked button is gone: the focus goes to its section's Revert, else its heading
    const sec = [...tables.querySelectorAll("section.history")].find(s => s.dataset.target === target);
    if (sec) (sec.querySelector("[data-revert]") || sec.querySelector("h2")).focus();
  }
  async function undo(id, target) {
    try {
      await post(`/api/correction/${encodeURIComponent(id)}/undo`);
    } catch (e) {
      toast(e.message, true);
      redraw(target).catch(() => {});
      return;
    }
    try { await redraw(target); } catch (_) { /* the Undo is written: say so anyway */ }
    toast("Undone.");
  }
  let busy = false; // one Revert at a time: a double click must not meet its own "already reverted"
  tables.addEventListener("click", async e => {
    const b = e.target.closest("[data-revert]");
    if (!b || busy) return;
    busy = true;
    const target = b.closest("section.history").dataset.target, said = b.dataset.back;
    try {
      const r = await post(`/api/correction/${encodeURIComponent(b.dataset.revert)}/revert`);
      try { await redraw(target); } catch (_) { /* the revert is written: Undo must show anyway */ }
      // the names keep their own Undo (the server refuses this one): the toast answers without it
      toast(said, false, b.hasAttribute("data-no-undo") ? null : () => undo(r.recorded[0], target));
    } catch (err) {
      toast(err.message, true);
    } finally {
      busy = false;
    }
  });
  const ids = document.getElementById("show-ids");
  if (ids) ids.addEventListener("change", () => document.querySelector("main").classList.toggle("show-ids", ids.checked));
})();
