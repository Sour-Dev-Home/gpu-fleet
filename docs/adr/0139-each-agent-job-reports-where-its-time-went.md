# 0139. Each agent job reports where its time went

**Status:** Accepted (maintainer, 2026-12-21)
**Date:** 2026-12-21
**Builds on:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md), [0129](0129-an-agent-job-can-stop-for-a-decision-and-reports-progress.md)

## Context
Agent jobs on the laptop are slow, and the records can't say why. The hand-backs of the last 8 laptop jobs
(2026-12-20/21) show:

- **Elapsed time:** from 15 min to 1 h 52 min for jobs that finished. One job failed at exactly 7,204 s, the
  2-hour limit.
- **Ruled out:** none waited at the usage limit (`usage_wait_minutes` 0), none re-ran its hand-back checks
  (`resumes` 0), and admission holds cost seconds (ADR 0137).
- **So the time is spent inside the Claude session.** A running job showed 81 tool calls in 75 minutes, about one a
  minute.

What we can't tell is whether that minute goes to the model or to the commands it runs: `dotnet` builds and tests,
the checks, gate waits on a laptop CPU. Progress reports (ADR 0129) keep only the latest count, not a history. The
fixes for the two causes differ completely, so measure before changing anything.

The session log (`<config>/projects/*/<session>.jsonl`, found by `progress.find_transcript`) stamps every message
and tool call with a time. Today it never leaves the laptop, and the timeline keeps it there.

## Decision
1. **A timeline from the session log, metadata only.** When the job ends, the worker reads the job's session log
   and adds a `timeline` object to the hand-back.
   - **Model time:** the gaps between a tool result (or the prompt) and the next assistant message.
   - **Tool time by kind,** from each tool call to its result, matched by the tool-use id. Overlapping calls are
     counted once in the wall-clock split.
   - **Only the job's own events count.** A follow-up job resumes its first job's session and log, so events stamped
     before this job's start are dropped.
   - **Model and tool spans can overlap** if a tool starts before the assistant message ends, so the two can add up
     to more than the job's elapsed time. The CLI says so.
   - **Bash commands go into a fixed set of kinds:** `build`, `test`, `check`, `gate`, `git`, `gh`, `other`.
     - Quoted text is dropped first, and the command is split at `&&`, `||`, `;`, `|` and newlines.
     - Each part is named by the program it starts with, so `git commit -m "fix pytest"` is git, not test.
     - Across parts, the first kind in the order check, gate, build, test, gh, git wins.
     - Only the first 4,096 characters are read, which bounds the parser's worst case.
   - **Other tools** count under their tool name: Read, Edit, Agent and so on. An MCP tool counts under its server
     only (`mcp__<server>`).
   - **The ten slowest calls,** each as kind and seconds only.
   - **Worker overhead:** from the lease to Claude's start, and the hand-back checks. Measured by the worker, not
     read from the log.
2. **Only names, kinds, counts and seconds leave the laptop.** No command text, paths, file contents, tool inputs or
   outputs, or model text. This is the same line ADR 0129 draws for progress reports.
3. **A failure never touches the job.** If the log is missing or unreadable, the hand-back carries
   `timeline: null`, the job's outcome is unchanged, and the worker logs one warning.
4. **The desktop can read it.** `fleet-agent timeline <job_id>` prints a job's timeline from its hand-back in the
   inbox.

## Consequences
- Every laptop job from now on says whether it was model-bound or tool-bound, and which kind of tool cost most.
- A fix (shared build output, a Defender exclusion, smaller briefs) can be measured before and after.
- **Not covered:** a subagent inside a job writes its own session log, so the timeline records only the parent's
  Agent call as one span. Its inside stays unseen until it's needed.
- **Pattern upkeep:** a new kind of slow command shows as `other` until a pattern is added.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Read Claude's own session log | Wrap every command in a timer | Depends on the log's format, which Claude Code may change | A Claude Code update breaks the parser |
| Fixed command kinds by pattern | Send the command's first word | Unknown commands show as `other` | `other` is a large share of tool time |
| One timeline at the end, in the hand-back | A running timeline in each progress report | No live split while a job runs | A long job needs diagnosing while it runs |
| Parent session only | Also read the subagents' logs | A subagent counts as one Agent span | Agent spans are a large share of the time |

## Alternatives considered
- **Profile the laptop by hand** (Task Manager, a watched job). It answers once, for one job, and leaves nothing for
  the next.
- **Ask the laptop session to time a build.** That is useful as a single number, and it is requested alongside this
  ADR. But it can't split model time from tool time inside a real job.
