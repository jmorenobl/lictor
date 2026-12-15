# ADR-0023: Each invocation of `lictor run` may have a budget, and pauses between scenarios past it

## Status
Accepted (2026-12-02), for 0.27.0. It comes from friction S61, seen using Lictor on a real
project.

## Context
A run's cost and duration grow with the size of the milestone. In the case seen, a milestone
somewhat larger than the one before it cost twice as much and took twice as long, without a single
failure. Nothing
bounded either: whoever launched the run could only watch the journal from outside, and killing the
process left the run in the middle of a scenario. The figure was known when the run had already
ended.

## Decision
1. **A budget per invocation.** `limits.budget` in `lictor.json` (`cost_usd`, `minutes`, either or
   both) and `lictor run --max-cost <usd> --max-minutes <n>`. An option given on the command goes
   over the written value of the same kind. It counts from the start of each invocation: what the
   run had spent before, and when this invocation began (`Invocation`, set by the command before
   each `invoke`). A resume is a new invocation with a budget of its own.
2. **Checked between scenarios, never inside one.** `pick_next` checks it before taking the next
   pending scenario (`budget_exceeded`, domain). The scenario that crossed the budget ends, its
   refactor included. Cutting a call would throw away work already paid for.
3. **A pause, not an end.** Past the budget, the run goes through the `pause` node with the reason
   `budget` and `resume_to: pick_next`, as a rate limit does. The command exits with **60**, a new
   code: «paused by the budget; `lictor run` resumes». No scenario is blamed.
4. **Outside the fingerprint.** `limits.budget` stays out of `config_fingerprint`, as retention
   does, so changing it never blocks a resume.

## Consequences
- An automated launcher can cap what one invocation spends and decide what to do at 60, with the
  run resumable as it was.
- A single call can still go past the budget: the driver's, or a scenario's. The budget bounds the
  invocation between scenarios, not one call.
- Partitioning a milestone by a glob of feature files (`--features`) was considered and left out.
  The seal covers all of `features/`, and one driver call covers every new scenario: a subset would
  leave sealed, pending scenarios and make «finished» ambiguous. Committing a milestone's features in
  batches already partitions it, and with the integrated ones named in a line (S65) it no longer
  grows the driver's prompt.

## Amendment for 0.36.0 (2026-12-15): the budget is checked before each call of the driver too

Seen in aip-runner (§9.1 of its feedback): `lictor run --max-cost 0.01` on a project with nothing
pending still called the driver. Two changes follow. A run with nothing pending no longer calls
any agent (it only runs the greens on HEAD, see «A run with nothing pending calls no agent» in
`docs/internals/agent-and-lifecycle.md`). And point 2 grows: `build_driver` checks
`budget_exceeded` before each call of the driver, its retries included, and past it pauses with
`budget` and `resume_to: build_driver`; the exit (60) says it stopped before calling the driver.
The call that crosses the budget still ends, as a scenario does: nothing is cut inside a call.
