// The story-bible page's choices (task 13g), pure over the data pages.bible_page embeds; bible.js does the DOM and
// review/tools/js-check.mjs tests these in Node. Speaker cards come from bible.speaker_cards: {speaker, shown,
// frames: [{scene, t, end, src, text, box, listen}]}, shown already the token's stand-in.
"use strict";
(function (root) {
  const GRID = 0.5; // the preview proxy's keyframe grid (media.snap): a clip from a grid time starts exactly there
  const MAX_CLIP = 60; // seconds; a click plays a shot or a line, never a whole scene
  const NO_END = 6; // seconds played when the end is not known
  const LINE_LEAD = 2; // a line plays from a little before its voice, so the face and the box are on screen

  const snap = t => Math.max(0, Math.floor(t / GRID + 1e-6) * GRID);
  const plural = (n, one) => `${n} ${n === 1 ? one : one + "s"}`;

  // ---- the card's state and the page's To do (ADR 0083; spec 2026-12-05, Bible) ----
  // The state pill, first that applies (pages.bible_page renders the same before the page is live).
  const cardState = (e, dirty) => dirty ? { kind: "todo", text: "unsaved" }
    : e.needs_place ? { kind: "todo", text: "needs placing" }
    : !(e.picked || []).length ? { kind: "plain", text: "no shots" }
    : { kind: "ok", text: "saved" };
  const LOCK = "Confirm locks the bible for pass 2.";
  // Confirm (spec: "disabled until every card is saved"): the server's state first, since a blocker there (no
  // table, a card to place) is not lifted by a save, so it is the one reason shown (final re-review N3); otherwise
  // unsaved cards disable it and the reason names their count. Warnings never reach here: the server leaves Confirm on.
  const confirmState = (server, unsaved) => server.disabled || !unsaved ? server
    : { disabled: true, why: `Save the ${plural(unsaved, "card")} in the list first. ${LOCK}` };
  // To do, in the spec's order: needs placing (with placed again), filled in not saved, no shots, unsaved edits.
  // The server renders place, moved and shots (pages.bible_todo); bible.js adds filled and unsaved.
  const TODO_ORDER = ["place", "moved", "filled", "shots", "unsaved"];
  const todoInsertAt = (kinds, kind) => {
    const i = kinds.findIndex(k => TODO_ORDER.indexOf(k) > TODO_ORDER.indexOf(kind));
    return i < 0 ? kinds.length : i;
  };
  // The header's "N of M cards saved", the rest of the line (prompt version, date) kept.
  const savedLine = (saved, total, line) => {
    const rest = line.includes(" · ") ? line.slice(line.indexOf(" · ")) : "";
    return `${saved} of ${plural(total, "card")} saved${rest}`;
  };

  const tickedScenes = groups => groups.filter(g => g.ticked).map(g => g.scene);

  function splitProblem(ticked, total) {
    if (!ticked.length) return "Tick \"not this one\" on the scenes to move to a new entity first.";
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

  // A card's frames (e.cands, from bible.card_frames: its candidate shots and every shot it is placed in, in story
  // order) against what is picked (e.picked: [scene, shot] pairs). A picked frame offers "remove", a greyed one
  // "add"; `on` is what a click posts; `toggle` false (a placed shot that is not a candidate) offers neither. A frame
  // whose shot is unknown (src null) stays listed, without a picture. `text` is the caption's dialogue line.
  function candidateChoices(e) {
    const picked = new Set((e.picked || []).map(p => `${p[0]}:${p[1]}`));
    return (e.cands || []).map(c => {
      const is = picked.has(`${c.scene}:${c.shot}`);
      return { scene: c.scene, shot: c.shot, line: c.line, t: c.t, end: c.end ?? null, src: c.src, text: c.text || "",
               toggle: c.toggle !== false, picked: is, label: is ? "remove" : "add", on: !is };
    });
  }

  // A card with no candidates lists only the shots it is placed in, so a removed one would leave its grid with no
  // way back (final re-review N1). The page keeps what it removed ({...choice, at: its index then}) and shows it
  // there again, marked removed, with "add"; once the server lists it again it is not added twice.
  const keepRemoved = (list, removed) => {
    const out = list.slice(), have = new Set(list.map(c => `${c.scene}:${c.shot}`));
    for (const r of removed || []) {
      if (have.has(`${r.scene}:${r.shot}`)) continue;
      out.splice(Math.min(r.at ?? out.length, out.length), 0,
        { ...r, picked: false, removed: true, toggle: true, label: "add", on: true });
    }
    return out;
  };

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

  root.BiblePlan = { placeFromClick, placeNote, markerAt, placedOffer, placedFill, GRID, MAX_CLIP, NO_END, LINE_LEAD, tickedScenes, splitProblem, mergeChoices, clipOf, clipUrl, labelChoice, candidateChoices, keepRemoved, speakerLock, unsavedFields, reloadProblem, cardState, confirmState, TODO_ORDER, todoInsertAt, savedLine };
})(globalThis);
