// The story-bible page's choices (ADR 0092), pure over the data pages.bible_page embeds (data-entities: {id, kind,
// label, full, speaker, shown, needs_place, moved, frames: [{scene, shot, t, end, src, text, picked, shown}], ...});
// bible.js does the DOM and review/tools/js-check.mjs tests these in Node. Marks are {"scene:shot": "keep"|"drop"}.
"use strict";
(function (root) {
  const GRID = 0.5; // the preview proxy's keyframe grid (media.snap): a clip from a grid time starts exactly there
  const MAX_CLIP = 60; // seconds; a click plays a shot or a line, never a whole scene
  const NO_END = 6; // seconds played when the end is not known
  const LINE_LEAD = 2; // a line plays from a little before its voice, so the face and the box are on screen

  const snap = t => Math.max(0, Math.floor(t / GRID + 1e-6) * GRID);
  const plural = (n, one) => `${n} ${n === 1 ? one : one + "s"}`;

  // ---- marks, done, tiles and the list (ADR 0092). Marks are {"scene:shot": "keep"|"drop"}; entities are the
  // shape pages.bible_page embeds as data-entities. ----
  const key = (scene, shot) => `${scene}:${shot}`;
  const frameOf = e => e.frames || [];
  const unanswered = (e, marks) => frameOf(e).filter(f => !(key(f.scene, f.shot) in (marks || {})));
  // Same rule as bible.done_of, plus the page's unsaved fields: placed, saved, and every frame (shown or hidden)
  // answered; a character with no frames is done once its label and full are written.
  const doneOf = (e, marks, dirty) => {
    if (e.needs_place || dirty) return false;
    if (!frameOf(e).length) return !!(String(e.label || "").trim() && String(e.full || "").trim());
    return unanswered(e, marks).length === 0;
  };
  const firstToMark = entities => {
    const open = entities.find(e => !e.done);
    return open ? open.id : entities.length ? entities[0].id : null;
  };
  // A tile shows the suggestion only until it is answered; nothing is ever pre-pressed. `hint` is the suggestion's
  // text either way: an answered tile keeps it in the layout, unseen, so Keep | Drop never shift on a click.
  const tileState = (choice, mark, ticked) => ({
    m: mark || "", pressed: mark || null,
    hint: choice.picked ? "Suggested: keep" : "Suggested: drop",
    suggested: mark ? "" : choice.picked ? "Suggested: keep" : "Suggested: drop",
    split: !!ticked, canSplit: !!choice.picked,
  });
  // "Keep the rest as suggested": every unanswered frame, hidden ones too, gets keep when picked, else drop. `busy`
  // holds the keys with an answer still in flight: the reviewer's own answer, never overwritten by the suggestion.
  const restAnswers = (e, marks, busy) => {
    const skip = new Set(busy || []);
    return Object.fromEntries(unanswered(e, marks).filter(f => !skip.has(key(f.scene, f.shot)))
      .map(f => [key(f.scene, f.shot), f.picked ? "keep" : "drop"]));
  };
  // The button's N: the frames restAnswers would post, so it never counts one whose answer is in flight.
  const restCount = (e, marks, busy) => Object.keys(restAnswers(e, marks, busy)).length;
  // A reply that wrote nothing (the stored answers again) has nothing to undo.
  const undoable = r => !!(r && Array.isArray(r.recorded) && r.recorded.length);
  // The header's meta line from the current pick (pages.bible_page renders the same before the page is live):
  // "8 shots in 3 scenes"; anything but a character has its kind first ("place · 8 shots in 3 scenes").
  const metaLine = (kind, picked) => {
    const p = picked || [];
    const text = `${plural(p.length, "shot")} in ${plural(new Set(p.map(x => x[0])).size, "scene")}`;
    return kind !== "character" ? `${kind} · ${text}` : text;
  };
  // "Splits off" ticks only on scenes that still have a picked shot: a scene whose last pick was dropped hides its
  // toggle, so a tick left on it could never be taken off.
  const liveTicks = (ticked, picked) => [...(ticked || [])].filter(s => (picked || []).some(p => p[0] === s));
  // The character in the URL (#c=<id>), or null; a malformed escape (#c=%E0) is no hash, not an error.
  const hashId = hash => {
    const m = /^#c=(.+)$/.exec(hash || "");
    if (!m) return null;
    try { return decodeURIComponent(m[1]); } catch { return null; }
  };
  // One entity's mark posts, one after another: each reply is the whole marks map, so a reply applied out of order
  // would show answers the server no longer holds. run(job) starts job after every earlier one has settled and
  // returns job's own promise; a failed job does not stop the next.
  const serial = () => {
    let last = Promise.resolve();
    return job => {
      const p = last.then(() => job());
      last = p.catch(() => {});
      return p;
    };
  };
  // After a refresh from the server: the tiles are redrawn (not only repainted) when what tile() builds from
  // changed: the frames listed, placing on or off, or the place click (the marker).
  const redrawNeeded = (old, fresh) => {
    const keys = x => (x.frames || []).map(f => key(f.scene, f.shot)).join(",");
    const at = x => JSON.stringify(x.place || null);
    return keys(old) !== keys(fresh) || !!old.needs_place !== !!fresh.needs_place || at(old) !== at(fresh);
  };
  // The list's reason, first that applies (pages._clist renders the same before the page is live).
  const rowReason = (e, marks, dirty) => {
    if (e.needs_place) return "needs placing";
    if (dirty) return "not saved";
    const n = unanswered(e, marks).length;
    if (n) return `${plural(n, "frame")} to mark`;
    if (!frameOf(e).length && !doneOf(e, marks, false)) return "needs a label and a description";
    return "";
  };
  const cardState = (e, marks, dirty) => e.moved ? { kind: "stale", text: "placed again" }
    : doneOf(e, marks, dirty) ? { kind: "ok", text: "done" } : { kind: "todo", text: "to mark" };
  // Confirm: the server's blocker first (a mark does not lift it); else characters still to mark disable it; else,
  // when the draft skipped scenes, the unticked acknowledgement (the server would refuse the confirm without it).
  const ACK_WHY = "Tick the acknowledgement in How this page works first.";
  const confirmState = (server, notDone, ackMissing) => server.disabled ? server
    : notDone ? { disabled: true, why: `${notDone} ${notDone === 1 ? "character" : "characters"} still to mark` }
    : ackMissing ? { disabled: true, why: ACK_WHY }
    : { disabled: false, why: "" };
  const progressLine = (done, total) => `${done} of ${total} characters done`;
  const matches = (e, q) => {
    const s = String(q || "").trim().toLowerCase();
    return !s || [e.shown, e.label].some(v => String(v || "").toLowerCase().includes(s));
  };
  const moreLabel = hidden => `Show ${hidden} more`;
  const restLabel = n => `Keep the rest as suggested (${n})`;
  const splitLabel = n => `Split off ${plural(n, "scene")}`;

  const tickedScenes = groups => groups.filter(g => g.ticked).map(g => g.scene);

  function splitProblem(ticked, total) {
    if (!ticked.length) return "Mark Splits off on the scenes to move first.";
    if (ticked.length >= total) return "A split moves some scenes, not all: untick at least one.";
    return null;
  }

  // Merging a place into a character makes no sense, so only the same kind is offered.
  function mergeChoices(entities, selfId) {
    const self = entities.find(e => e.id === selfId);
    return entities.filter(e => e.id !== selfId && (!self || e.kind === self.kind))
      .map(e => ({ id: e.id, label: e.label, thumb: e.thumb }));
  }

  // The preview file starts at `from` (on the grid, so both of /media/{scene}/preview's paths agree) and plays to `to`.
  function clipOf(start, end, lead) {
    const from = snap(Math.max(0, start - (lead || 0)));
    let to = typeof end === "number" && end > start ? end : start + NO_END;
    to = Math.min(to, from + MAX_CLIP);
    return { from, to };
  }

  const clipUrl = (scene, c) =>
    `/media/${encodeURIComponent(scene)}/preview?from=${c.from.toFixed(3)}&to=${c.to.toFixed(3)}`;

  // The label after "Who is this" changes (task 13h). info is bible.speaker_labels' {suggest, locked} for the chosen
  // speaker (null for "(none)"); last is the suggestion this card last filled in; kept is the label from before a
  // lock (null when unlocked). A lock (the protagonist) sets the fallback, read-only; a suggestion (a role box, "the
  // aged lord") fills the label only while it is untouched (the draft's label or the last suggestion), so nothing
  // the maintainer typed is ever overwritten. Returns the next {label, readOnly, last, kept}.
  function labelChoice(info, current, draft, last, kept) {
    const base = kept != null ? kept : current; // the label as it stands without the lock
    if (info && info.locked)
      return { label: info.locked, readOnly: true, last, kept: base === info.locked ? draft : base };
    const auto = last != null && base === last;
    if (info && info.suggest && (base === draft || auto))
      return { label: info.suggest, readOnly: false, last: info.suggest, kept: null };
    if (auto) return { label: draft, readOnly: false, last: null, kept: null }; // the suggestion followed the link
    return { label: base, readOnly: false, last, kept: null };
  }

  // "Who is this" is set by the script, not by hand, on a speaker-first draft, for an entity that has a speaker
  // (a split-off one has none, and may be linked by hand).
  const speakerLock = (method, speaker) =>
    method === "speaker-first" && speaker ? { disabled: true, note: "set from the script" } : { disabled: false, note: "" };

  // A card's typed-but-unsaved fields: the ones whose value differs from what the server last rendered (2026-12-05:
  // a shot's add refreshed the card from the server and wiped a label the maintainer had typed but not saved).
  const FIELDS = ["label", "full", "speaker"];
  const unsavedFields = (saved, now) => FIELDS.filter(f => (now[f] ?? "") !== (saved[f] ?? ""));
  // Before an action that reloads the whole page: the sentence that stops it, or null. `dirty` is the ids of cards
  // with unsaved fields.
  const reloadProblem = dirty => dirty.length
    ? `${dirty.join(", ")} ${dirty.length === 1 ? "has" : "have"} unsaved changes: Save ${dirty.length === 1 ? "it" : "them"} first`
    : null;

  // ADR 0080: a click on a candidate frame of a card that needs placing. rect is the image's getBoundingClientRect();
  // the result is the click as fractions of the image (y down), kept inside 0..1; null before the image has a size.
  const clamp01 = v => Math.min(1, Math.max(0, v));
  const round4 = v => Math.round(v * 10000) / 10000;
  function placeFromClick(rect, clientX, clientY) {
    if (!(rect.width > 0 && rect.height > 0)) return null;
    return { x: round4(clamp01((clientX - rect.left) / rect.width)), y: round4(clamp01((clientY - rect.top) / rect.height)) };
  }
  const placeNote = place => place ? `placed: ${place.scene} shot ${place.shot}` : "";
  // Where the marker sits on the frame of (scene, shot): CSS percentages, or null when the click was on another shot.
  const markerAt = (place, scene, shot) => place && place.scene === scene && place.shot === shot
    ? { left: `${round4(place.x * 100)}%`, top: `${round4(place.y * 100)}%` } : null;
  // The description bible.placed.json holds for a card that still needs placing: what "Use this description" sends
  // as the normal edit. A card with typed or applied text is an ordinary card (the server drops needs_place).
  const placedOffer = e => e.needs_place && e.placed && String(e.placed.label || "").trim() && String(e.placed.full || "").trim()
    ? { label: e.placed.label, full: e.placed.full } : null;
  // What that description puts into the card's boxes on load: only the empty ones, never over text already there
  const placedFill = (offer, now) => !offer ? {} : Object.fromEntries(
    ["label", "full"].filter(k => !String(now[k] || "").trim()).map(k => [k, offer[k]]));

  // ADR 0097: one answer per suggested scene. The page's buttons carry "yes" (On screen) and "no" (Not here).
  const SEEN = { yes: true, no: false };
  const seenBody = (id, scene, value) => value in SEEN ? { action: "seen", id, scene, accept: SEEN[value] } : null;
  const seenToast = (name, scene, accept) => accept ? `${name} is on screen in ${scene}.` : `${name} is not in ${scene}.`;
  const seenPressed = answer => answer === true ? "yes" : answer === false ? "no" : null;

  root.BiblePlan = { seenBody, seenToast, seenPressed, placeFromClick, placeNote, markerAt, placedOffer, placedFill, GRID, MAX_CLIP, NO_END, LINE_LEAD, tickedScenes, splitProblem, mergeChoices, clipOf, clipUrl, labelChoice, speakerLock, unsavedFields, reloadProblem, key, doneOf, firstToMark, tileState, unanswered, restAnswers, rowReason, cardState, confirmState, progressLine, matches, moreLabel, restLabel, splitLabel, serial, redrawNeeded, restCount, undoable, metaLine, liveTicks, hashId, ACK_WHY };
})(globalThis);
