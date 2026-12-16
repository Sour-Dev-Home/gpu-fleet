# 0110. A chapter runs from fleet-review, one step at a time

**Status:** Accepted (by the maintainer, 2026-12-15)
**Date:** 2026-12-15
**Amends:** [0069](0069-runner-broker-signed-admin-transfers.md) (what fleet-review may run).

## Context
Only pass 1 and the shot descriptions could be started from the site, one scene at a time. Finding the scenes, the cast
draft, pass 2 and the export were commands in a terminal, and none of them said how far along it was. The maintainer
wants to take a chapter from its video to its export on the site, and to film it.

## Decision
1. **Nine steps, fixed in code:** Add video, Find scenes, Confirm borders, Pass 1, Describe shots, Cast and names, Pass 2,
   Review and listen, Export. A request names a chapter, a step or a listed video, never a command or a path.
2. **What is done is read from the files and the corrections log on every request.** Only a step's time, how it last
   ended, its dead jobs, how many shots the queue had read, and a hash of what pass 2 read per scene are saved (`review/pipeline/<chapter>.json`).
3. **One step runs at a time over all chapters,** and never beside a scene's own run.
4. **A step starts when every step before it is done.** The person's steps have no start; they link to their page.
5. **Progress is one line per item:** a command run with `FLEET_PROGRESS=1` prints
   `::progress {"step", "done", "total", "item"}`. Ids and counts only. Without the variable the output is as before.
   Steps that leave a file per item are counted from the files; pass 1 is counted from the broker.
6. **The page polls** `GET /api/chapter/{id}/pipeline` each second while a step runs.
7. **Stop ends the step's whole process tree.** Finished items stay, and Start goes on from them. Pass 1 jobs already
   queued stay in the queue.
8. **Retry on pass 1 puts dead jobs back in the queue first.** The same batch gives the same job ids, so queuing again
   alone would change nothing.
9. **The admin token's rules from ADR 0069 hold:** read live, given only to the broker's commands, redacted everywhere.

| Route | Does |
|---|---|
| `GET /api/videos` | Lists the videos in the data folder, with length and the chapters that use them |
| `POST /api/chapters` | Ties a video to a new chapter id |
| `GET /api/chapter/{id}/pipeline` | Every step's status, counts, time, time left and reason |
| `POST /api/chapter/{id}/steps/{step}/start` and `/stop` | Starts or stops a step |

## Consequences
- A chapter needs no terminal after `fleet-review serve --table`.
- A moved border or a new pass 1 prompt version reopens pass 1. A changed cast, names or shot description reopens pass 2;
  its unchanged scenes cost no Claude usage. Pass 2 files written by command have no hash, so they count until the first
  run from the site.
- A scene a command skips or fails is named with its reason, and fails the step. Other scenes' pass 1 results still come
  home.
- On chapter 1 (11 scenes, 231 shots) one status read takes about 0.11 s once the files have been read, 0.46 s the first
  time.
- A step that is done cannot be run again from the site, for example to redo the cast draft. That stays a command, as
  does replacing a cancelled job (it needs a new batch name).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| State read from disk each time | A saved "done" per step | About 0.1 s per poll | A chapter takes over 0.5 s per read |
| Polling each second | Server-sent events | Up to a second of delay | Several people watch one run |
| One step at a time | Steps side by side | Describe could overlap with pass 1 | A chapter's waiting time matters more than a free PC |
| A printed line as the hook | A callback URL or a progress file | Progress is lost if a command's output is | A step runs on another machine |
| Steps in code | A workflow tool such as Airflow | Schedules, retries and history for free | Chapters run unattended |

## Alternatives considered
- **One "run everything" button:** three steps need a person, and a failure in the middle would be harder to read.
- **Starting each scene's existing run in turn:** scene 2's shots would not be queued until scene 1 was read, so a second
  worker would sit idle at the end of every scene.
