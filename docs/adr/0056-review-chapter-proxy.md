# 0056. fleet-review cuts scene previews from a per-chapter 540p proxy

**Status:** Accepted (maintainer, 2026-12-03)
**Date:** 2026-12-03
**Amends:** [ADR 0046](0046-local-review-app-and-corrections-log.md) (how previews are produced; 0046 is not superseded)

## Context
Each scene preview re-encoded a window of up to 100 s from the 1080p60 source (libx264 veryfast crf 23). On the real
footage that is slow enough to make every scene and chapter-view click wait. Measured 2026-12-03 (1080p60 H.264):
- source to 540p proxy re-encode: about 17x real time (120 s of video in 6.9 s, about 190 KB/s);
- a 30 s `-ss X -i proxy -t 30 -c copy` cut: 0.06 s, and it starts exactly at X when X is on the proxy's keyframe grid
  (a keyframe every 30 frames, 0.5 s);
- re-encoding 30 s from the proxy: 1.3 s.

## Decision
- **One proxy per (source hash, chapter)**, covering the chapter's span: the lowest widened scene-window start to the
  highest widened scene-window end (`pages.window(widen=True)` over all its scenes, movies included), start floored to
  0.5 s. Encode: 540p (`scale=-2:540`), libx264 veryfast crf 26, `-g 30 -keyint_min 30 -sc_threshold 0 -r 60` (keyframes
  stay exactly on the grid), aac, `+faststart`. Cached under `<data>/review/cache` as `proxy-v1|sha|start|end`; a widened
  span is a new key and a new proxy.
- **Built in a background thread at `serve` start**, every chapter, one at a time, ffmpeg in its own process group (as
  every other cut, so Ctrl+C stops only the server). A per-proxy lock means two builds of one proxy never run together.
- **Previews:** when the chapter's proxy exists and covers the window, the window start is snapped down to the 0.5 s
  grid and the slice is stream-copied from the proxy (key `preview-v3`; `-frames:v` caps it exactly and
  `-avoid_negative_ts disabled` keeps the first frame at t=0). Otherwise the old path runs, but at 540p crf 26 (about 2x
  faster, key `preview-v3-enc`).
- **The page and the file agree on t=0.** The scene page floors its window start to the grid whether or not the proxy
  is built yet (`data-from` and the video `src`), and the preview route does the same and also sends it as the
  `X-Preview-Start` header. Frame math in `review.js` is unchanged. `/frame` (full-resolution stills) is unchanged.
- Pass 1 is untouched: `fleet-segment` cuts shots from the source.

## Consequences
- Previews open in well under a second once a chapter's proxy is built (first start of a chapter: about 1 min of CPU
  for a 15 min chapter, once).
- Disk: about 170 MB per 15 min of chapter (190 KB/s), in the git-ignored cache.
- Until the proxy exists, previews use the 540p re-encode fallback.
- The review screen shows 540p, not 1080p. Border decisions are made on frame positions, not detail; `/frame` stills
  stay full-resolution for cards.
- The window start can sit up to 0.5 s before where the unsnapped window would start; the slider range grows by that.
- A proxy is built per span, so widening a scene beyond the chapter's span (or moving a border outward) can leave an
  older proxy of that chapter in the cache. Cache files can be deleted at any time.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A per-chapter 540p proxy and stream-copied preview slices | A 540p re-encode per scene preview from the source | About 1 min of CPU and about 170 MB disk per chapter up front, and a start snapped to 0.5 s; previews cost 0.06 s each instead of seconds | Disk becomes tight, or sources stop being re-cut often enough to pay back the build |
| CPU x264 for the proxy | GPU encode (AMF): measured no faster (decode-bound, 2.2 s against 2.0 s) and 1.8x larger | Nothing measurable; the CPU build is once per chapter | Decode stops being the limit (a faster source decoder, a longer chapter) |
| Cutting slices and telling the page the snapped start | Serving the whole proxy and having the page seek by an offset | One extra cached file per window | The page needs the whole chapter on one timeline (the page change is larger, and every seek and frame step would change) |

## Alternatives considered
- **(a) Per-scene 540p re-encode, no proxy:** no up-front cost and no snap, but 1.3 s to several seconds per new
  window, again after every border change that widens the window. Kept only as the fallback.
- **(b) GPU encode of the proxy:** AMF measured no faster than CPU (the decode of 1080p60 H.264 is the limit) and
  files were 1.8x larger. Rejected.
- **(c) Serve the whole proxy with a page-side offset:** one file per chapter, but the page then needs an offset in
  every seek, slider, frame step and Set-here call, which is where frame-exactness bugs would come from. Rejected for now.
