# The ideal blind player's experience of Metaphor's story scenes: a north star, and the gaps to it

**Date:** 2026-12-04. **Status:** research note for the maintainer; nothing here is decided. **Scope:** how an
accessibility mod should describe story scenes (in-engine dialogue scenes and pre-rendered movies) to a blind
player, with technical limits set aside, then measured against today's pipeline and the decisions of 2026-12-04.

Sources are numbered `[S#]` (web, list in Appendix A) or given as `file:line` (this repo; `mod:` = the
metaphor-accessibility repo, `mod#N` = its issues). Anything not backed by a source is marked
`[NEEDS VERIFICATION]`. Unqualified `player-model.json` means `review/src/fleet_review/player-model.json` on branch
feat/listening-room; ADRs 0054-0055 are cited from that branch and ADR 0065 from docs/box-detector. All scene
content below is invented placeholder text, not the game's.

---

## 1. The north star, from the player's chair

> **I follow the story as well as a sighted player does, at the same pace as the voices, and I never have to choose
> between hearing a line and hearing what happened.** What matters to the plot reaches me without my asking, at the
> moment it matters, while the game waits. Everything else is one key away, and I can always go back and hear again.

Four moments, as the player hears them:

**An in-engine dialogue scene.** The screen fades in. Before the first voice, a short orientation: *"Night. A
crowded tavern. The Knight sits alone by the fire."* The first voice plays. When the voice ends, the box stays open:
the game is waiting for me. I press A. A soft tone, then, before the next voice: *"A hooded woman sits down across
from him."* (the game holds the box until this ends; a second A would skip it). Her voice starts. Three boxes later
she smiles, which the words don't tell me; nothing is said automatically, because it doesn't change the story, but
the tone tells me there is more, and F gives me *"She smiles, and slides a sealed letter across the table."* A second
F repeats it; holding F gives the fuller version. If I want to know who is speaking, the speaker's name is said when
the speaker changes, not on every box.

**A movie (pre-rendered cutscene).** Before it plays I hear a scene card at my own pace: *"A movie: the royal
square at dawn, crowds and banners."* During the movie, short descriptions sit in the silences. When something
essential can't fit (*"The bell tower collapses onto the square."*), the movie pauses, the description plays, and the
movie resumes. When it ends I can press F to hear a recap of what was described.

**A scene with no dialogue.** The camera pans over a burning village for twenty seconds. Nothing competes with
speech, so descriptions play by themselves, paced by the shots: *"Smoke over rooftops." ... "A child runs between
the houses."*

**A choice.** A question appears with two answers. Before the options are read, the context I need to choose:
*"The Stranger holds out her hand, waiting."* Then the options. F during the choice repeats that context. Nothing
interrupts the option reading.

At any time: a key replays the last description, another steps back through this scene's descriptions, and a
verbosity setting (off / essential / brief / full) changes how much is said automatically.

## 2. Principles, each with its sources

1. **Describe what the audio doesn't carry, and only what's needed to follow the story.** AD fills pauses with
   "actions, characters, scene changes" [S3]; it covers plot-critical visuals, and "plot-pertinent dialogue ... should
   always take priority" [S6]; game descriptions are "concise" [S13]. (DCMP's who/what/where/when order and "don't
   interpret" are commonly cited but could not be fetched: `[NEEDS VERIFICATION]`.) This is already the mod's rule
   (mod#1025, design update item 1). It needs the dialogue as input, because a describer can't leave out what is
   heard without knowing what is heard.
2. **Never over a voice.** Standard AD uses existing gaps [S3]; where gaps are "insufficient", extended AD pauses the
   video [S1] [S2], and MAUR asks players be able to have the video paused automatically for a long description
   (EVD-2) [S4]. Blind players said the same on the mod's Discord (mod:docs/adr/0031:29-31). Tonight's listen
   showed it: recorded gaps of 0.3-1.3 s cannot hold ~4 s descriptions.
3. **A game gets extended AD for free.** Xbox's guideline says extended AD "temporarily pauses the video or scripted
   event" [S13]. In-engine scenes already stop at every box until the player presses A, so that wait is the pause.
   The ideal mod uses it rather than squeezing text into gaps.
4. **Essential visuals don't depend on a key press; detail does.** Netflix scopes AD to plot-critical visuals [S6],
   so a describer judges what is essential. Interactive, on-demand exploration helps with *extra* detail [S11], and
   preferences vary by viewing scenario [S9]. No study was found on what listeners miss when essential description
   is only on demand: `[NEEDS VERIFICATION]`; the reasoning (you can't ask for what you don't know you missed) is the
   author's.
5. **Control belongs to the player:** overflow handling (continue, stop or pause) with "user preference ... override
   authored option" (TVD-4), speed, volume and voice (TVD-5), and description tracks at several levels of detail
   (DV-3) [S4]. 13 of 15 participants valued controlling description length [S8]. Over a week, 8 users moved to
   shorter, less frequent descriptions [S10], an argument for brief defaults with more on request. Speech should be
   interruptible by a key [S16]. Experienced screen-reader users often read at 300 words per minute or more [S17], so
   the player's own rate wins.
6. **Predictable and distinguishable.** A cue that always means the same thing. Xbox's example gives descriptions a
   distinct voice [S13]. Last of Us Part I gives cinematic descriptions their own on/off switch and volume [S14].
7. **Accuracy before brevity.** A wrong description is worse than none. Another project's blind tester preferred
   detailed, correct text first (mod:docs/adr/0031:31-33). In [S8], participants called the extra viewing time the
   cost but said the detail was worth it. Names follow the game's reveals (mod#1025, design update item 4).
8. **Never speak scaffolding.** Placeholders, IDs and "line N" never reach the player (tonight's bug;
   docs/adr/0055 amendment 3, on feat/listening-room line 26).

## 3. Player controls and settings

| Control or setting | Default | Why |
|---|---|---|
| Scene orientation (summary) before the first voice | On, automatic | Scene changes are core AD content [S3]; costs no voice time before line 1 |
| Essential descriptions, automatic at the box wait ("before the box") | On | Principle 3-4: the game's own pause makes this extended AD; only text marked essential plays |
| Cue tone when a box has a description not spoken automatically | On | Tells the player more exists without speaking it (mod:docs/adr/0031:19) |
| F: read the current description; again: repeat; hold: full version | On | Levels of detail (DV-3) [S4], on demand [S11]; second press repeats as the mod plans (mod:docs/adr/0031:17-18) |
| Back/forward through this scene's descriptions (history) | On | Re-listening without replaying the scene; no source found asking for this exact control `[NEEDS VERIFICATION]` |
| Verbosity: off / essential (default) / every description / full text | Essential | Length control is wanted [S8] [S10]; preferences vary [S9] |
| Movies: pause for essential overflow | On | Extended AD [S1] [S4 EVD-2] [S13]; off for players who prefer the movie uninterrupted (TVD-4) [S4] |
| Movie scene card before playback, and a recap on F after | On | mod:docs/adr/0027:16 |
| Speaker names | On speaker change | mod#1408's rule (closed, implemented behind a testing setting); "every box" as a choice |
| Description voice and volume | Screen reader (default); narrator voice and its own volume as options | mod#1013 settings list; TVD-5 [S4]; distinct voice [S13]; own volume [S14] |
| Description speed | Follows the screen reader | Players already chose their rate [S17] |
| Flag key (too long / wrong / missing) | On, logs only | mod#1025 item 7; the only steady feedback loop from real players |

## 4. Gap analysis

Severity: **High** = a blind player loses story or trust; **Medium** = friction or quality loss; **Low** = polish.

| Aspect | Ideal | Today (2026-12-04) | Gap | Severity |
|---|---|---|---|---|
| Plot-critical visuals | Reach the player without a key press, during the box wait | On demand only: cue, then F (docs/adr/0055 line 18-25, branch feat/listening-room) | A player who doesn't press F misses essential story; the ADR names this trade-off itself | High |
| Knowing what matters | Each description tagged essential / detail by importance | Pass 2 output is `{summary, lines[{key, brief, full}]}`, no importance (docs/adr/0053:21-23) | Nothing to drive "automatic for essential" or verbosity | High |
| Not repeating the audio; knowing what a line refers to | Pass 2 reads the dialogue it describes around | Pass 2's prompt "never includes the script text" (docs/superpowers/specs/2026-12-03-pass2-design.md:98) | The model can't drop what's heard or describe the "that" in "look at that" | High |
| Movies | Card before; gap text; pause for essential overflow | Gap text plays automatically at its time; pause off and unverified (player-model.json:23-26; mod#1356 open) | Gaps of 0.3-1.3 s can't hold ~4 s text: overlap or truncation is certain | High |
| Validation with blind players | Defaults set from blind listeners' feedback | Defaults set by a sighted maintainer's ear; Discord feedback once (mod ADR 0031); contributor invites wait until the pipeline works (maintainer, 2026-12-02) | The whole design rests on a proxy listener | High |
| Continuity (story bible) | First appearance described fully, later briefly; names on reveal | Names: names.json, confirmed by hand (docs/adr/0053:25-28). Appearances: an optional per-scene context card; one model call per scene | No automatic cross-scene memory; repeats or omissions across scenes | Medium |
| Scene orientation | Before the first voice | After line 1's voice by default; before line 1 waits on spike mod#1424 (player-model.json:12) | The player hears a voice before knowing where they are | Medium |
| Speaker names | On speaker change (mod#1408) | `voiced_name_every_box` decided true (player-model.json:4), `name_once_per_scene` false | The room models a rule the mod has replaced; extra speech per box | Medium |
| Timing truth | True box open/close | Voice end from alignment; a mid-sentence pause read as the end; box detector deferred (docs/adr/0065:12,35) | Matters for automatic placement, not for on-demand | Medium (High once automatic placement ships) |
| Choices | Context before options; F works | F "does nothing during a choice" (mod:docs/adr/0031:18) | No context at the decision point | Medium |
| No-dialogue stretches | Descriptions paced by shots | Shots join to lines; shots before line 1 feed the summary (docs/adr/0053:16-19) | A long silent stretch collapses into one summary | Medium |
| Re-listening | History of the scene's descriptions | F repeats the current one only | No way back to an earlier description | Medium |
| On-screen text | Read when it carries story (titles, letters, signs) | Pass 1 records on-screen text (mod#1025 item 6); pass 2's use of it is not specified | Likely covered, unverified | Low `[NEEDS VERIFICATION]` |
| Sound effects | Not described when heard | No audio tagging; open decision (mod#1025 item 4) | Occasional "a door opens" over the door's own sound | Low |
| Scaffolding spoken | Never | "line N" fixed (docs/adr/0055 amendment 3) | Needs a guard test that no ID-shaped text is spoken | Low |

## 5. Recommended build order

| # | Step | What it unlocks for the player |
|---|---|---|
| 1 | **Pass 2 v2 input and output:** give it the scene's dialogue (for "already heard" and reference resolution; it still never copies it, the 6-word check stays) and add `importance: essential | detail` per entry | Descriptions that skip what's heard and explain what's referenced; the data every later step needs |
| 2 | **Ship the current mod baseline** (mod ADR 0031: summary, cue, F, repeat) with importance in the data | A playable chapter 1; first real blind feedback |
| 3 | **Blind listening round** on the 5-10 reference scenes (mod#1025 item 6), comparing on-demand vs essential-automatic | Defaults chosen by the people they're for |
| 4 | **Hold at the box** (the mod withholding A through its input hook; not mod#1413, which is unrelated, and not `PressWait`, a 100 ms press-stop window) so essential text plays before the next box | True extended AD in-engine; the "before the box" placement the maintainer heard as natural |
| 5 | **Summary before line 1** (mod#1424) | Orientation before the first voice |
| 6 | **Movie pause and scene card** (mod#1356) | Movies stop losing essential text |
| 7 | **Story bible across a chapter** (first appearance full, later brief) | Continuity across scenes |
| 8 | **History key, choice context, verbosity setting** | Re-listening; informed choices; per-player amount |
| 9 | **Box detector** (ADR 0065) | Exact placement for automatic text; times for unvoiced lines |
| 10 | **Sound-effect awareness** | Fewer redundant descriptions |

Steps 1 and 3 are cheap and change what everything else builds toward; step 4 is the largest player-visible win
and the largest technical unknown.

## 6. Open questions, each with a recommendation

1. **Is on-demand the default, or essential-automatic?** Recommend: on-demand only while the hold (step 4) doesn't
   exist, as an interim, and say so in ADR 0055; switch the default to essential-automatic when it does, if step 3's
   listeners agree.
2. **Who marks importance: the model, a rule, or the reviewer?** Recommend: the model proposes, the review queue
   (ADR 0046) confirms for the reference set; measure agreement before trusting it.
3. **Speaker names: every box or on change?** Recommend: follow mod#1408 (on change / first per voiced scene) and set
   `voiced_name_every_box` to undecided in player-model.json until the mod's testing setting is heard.
4. **May blind testers hear recordings of the room?** It means sharing copyrighted footage beyond the maintainer's
   backends (CLAUDE.md data rules). Recommend: test in-game with players who own the game, using the shipped data, or
   share audio-free text drafts; ask the maintainer before any recording leaves the PC.
5. **Should pass 2 see the dialogue?** It's `derived` data staying on the PC either way (GLOSSARY "Data class").
   Recommend: yes, as input only; keep the code check against copying.
6. **A separate description voice?** Recommend: offer it (mod#961) but keep the screen reader the default; ask the
   listeners in step 3.

---

## Appendix A. Web sources (fetched 2026-12-04)

Quotes came through a fetch tool's summariser. Check the wording on the page before quoting verbatim elsewhere.
[S4] was re-fetched and its quotes checked by hand.

| # | Source | Used for |
|---|---|---|
| S1 | W3C, Understanding SC 1.2.7 Extended Audio Description: https://www.w3.org/WAI/WCAG22/Understanding/extended-audio-description-prerecorded.html | Extended AD is made "by pausing the video" |
| S2 | WCAG 2.2, SC 1.2.7 (AAA): https://www.w3.org/TR/WCAG22/#audio-description-extended-prerecorded | Applies "where pauses in foreground audio are insufficient" |
| S3 | W3C, Understanding SC 1.2.5 Audio Description: https://www.w3.org/WAI/WCAG22/Understanding/audio-description-prerecorded.html | Standard AD uses existing pauses for actions, characters, scene changes |
| S4 | W3C, Media Accessibility User Requirements: https://www.w3.org/TR/media-accessibility-reqs/ | EVD-2 auto-pause; TVD-4 overflow choice, user overrides author; TVD-5 speed, volume, voice; DV-3 levels of detail |
| S5 | W3C WAI, Description of Visual Information: https://www.w3.org/WAI/media/av/description/ | Pausing as the practical route to extended AD |
| S6 | Netflix Audio Description Style Guide: https://partnerhelp.netflixstudios.com/hc/en-us/articles/215510667-Audio-Description-Style-Guide-v2-1 | Plot-critical visuals; dialogue takes priority; read on-screen text |
| S7 | ACB Audio Description Project, video games: https://adp.acb.org/video-games | Human vs TTS voicing is a recorded attribute |
| S8 | Guo and Hara, CustomAD: https://ar5iv.labs.arxiv.org/html/2408.11406 | 13/15 value length control; longer needs pauses (extended AD) |
| S9 | Jiang et al., CHI 2024: https://arxiv.org/abs/2403.10792 | Preferences vary by viewing scenario |
| S10 | ViDscribe (preprint, n=8, ~1 week): https://arxiv.org/abs/2603.14662 | Customised AD beats default; drift to shorter, fewer descriptions |
| S11 | SPICA: https://arxiv.org/abs/2402.07300 | Interactive on-demand detail; conventional AD omits detail and loads the listener |
| S12 | Game Accessibility Guidelines, audio description: https://gameaccessibilityguidelines.com/?p=3331 | AD in games; "cut-scenes may be a good place to start" |
| S13 | Xbox Accessibility Guideline 111 (archived copy; newer version on docs.xbox.com): https://learn.microsoft.com/en-us/gaming/accessibility/xbox-accessibility-guidelines/111 | Natural gaps; extended AD "temporarily pauses the video or scripted event"; concise; distinct voice; transcript fallback |
| S14 | PlayStation Blog, The Last of Us Part I accessibility features: https://blog.playstation.com/2022/08/26/the-last-of-us-part-i-full-list-of-accessibility-features/ | "Cinematic Descriptions": on/off, own volume |
| S15 | Game Developer on the same: https://gamedeveloper.com/business/naughty-dog-reveals-i-the-last-of-us-i-remake-s-full-accessibility-features | Shipped cutscene AD in a AAA game ("first" claim not repeated here) |
| S16 | AFB AccessWorld, Blindness Accessibility in Video Games: https://afb.org/aw/fall2023/Blindness-Accessibility-in-Video-Games-A-Deep-Dive | Speech interruptible by a key press |
| S17 | WebAIM, Designing for Screen Reader Compatibility: https://webaim.org/techniques/screenreader/ | Experienced users often read at 300+ words per minute |
| S18 | metaphor-accessibility README: https://github.com/Sour-Dev-Home/metaphor-accessibility | Current mod scope: dialogue reading; no cutscene description yet |

## Appendix B. Why "on demand by default" is a reasonable interim but not the north star

The 2026-12-04 decision (docs/adr/0055, amendment 2a, branch feat/listening-room) gets three things right. Nothing
is spoken over a voice. Nothing holds a press. The mod needs no new hook. Its own trade-off line names the cost: "a
description that matters is missed by a player who never presses F". The research supports both sides. Players want
control and, over time, less speech [S8] [S10]. Guidelines also treat description of plot-critical visuals as part
of the content, not an extra [S6] [S13], and the one AAA example makes cinematic description a switch that plays by
itself once on [S14]. A cue at every box with a new description, answered by F, turns the player into the person
who decides what is essential, without the information to decide. The two fit together if each description carries
an importance level. Essential text plays during the box wait, which is extended AD [S13]. Detail stays on F. Until
the hold exists, on-demand is the honest default, recorded as an interim.

The other 2026-12-04 decisions, checked against the north star:
- **Wait at boxes as the pacing:** agrees. That wait is the game's extended-AD pause.
- **Automatic before the box as a setting:** agrees with where it places text. It should become the default for
  essential text once the hold exists.
- **Scene summary automatic at the start:** agrees. Move it before line 1 when mod#1424 allows.
- **Speaker names at each box:** disagrees. The mod's own rule since mod#1408 is to name on the first line of a
  voiced scene and on speaker changes.
- **Movies play gap text automatically:** agrees for text that fits. It is wrong without overflow handling: tonight's
  gaps (0.3-1.3 s) cannot hold the text, and pausing is unverified (mod#1356). Until then, put essential movie text in
  the scene card before the movie and the rest in a recap on F.
- **Box detector deferred:** agrees while the default is on demand. It becomes urgent with automatic placement.

## Appendix C. What could not be verified

- The DCMP Description Key's AD rules (who/what/where/when, present tense, no interpretation): the page fetched held
  captioning guidance. The ACB games best-practices draft (.docx) could not be read, and Ofcom's AD content rules
  were not read.
- Any study of what blind listeners miss when essential description is only on demand. Any blind-gamer writing on
  brief vs detailed or automatic vs on-demand description in games. Any account of how community mods (Stardew
  Access, Factorio Access, Hearthstone Access) narrate story scenes.
- Whether The Last of Us Part I's descriptions pause cinematics or only use gaps, and whether Part II has cutscene
  description at all.
- Evidence about description spoken over dialogue specifically. The general research on overlapping speech
  (Stifelman 1994, MIT Media Lab) was found but not read.
- Repo-side items marked `[NEEDS VERIFICATION]` in the body: pass 2's use of on-screen text, and a guard test
  against spoken scaffolding.
