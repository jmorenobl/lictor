# ADR-0030: The test base is proved before anything is spent

## Status
Accepted (2026-12-24), for 0.39.0, with the design of the entry points (ADR-0029). It amends
ADR-0015: the start contract also covers what the scenarios stand on.

## Context
ADR-0029 judges every new driver by the call that enters an entry point (`enters`), and the
acceptance runs against the services the project declares. Both are written by a person, and both
can be wrong without anything failing: an `enters` that isn't the call the tests make rejects
every good driver, and a service no test uses, or one whose absence only skips the tests, makes
every green say less than it seems to. A run found it out by spending driver attempts, or never.

## Decision
1. **Each entry point in process has to be seen entering on HEAD**, by a green that names one or
   by the test base. `doctor` and a new run run those greens alone, once, in the control of the
   interface's impostor, told the entry points; and the base's control once the same way, with
   `base.paths` as the driver's folders. A point nobody entered is ✗ `config` (exit 10), with the
   cause its state gives. What counts is every entry the run saw, from any step or from none: a
   test of the base has no steps. If a point is still unseen, the rest of HEAD's greens run once
   more, only to see whether they enter it in other words: `named_by` is optional, and a literal
   may only match what is pending. Lictor never imports the project to look.
2. **The base is optional, and a person's.** Where it is declared, each service that the
   acceptance or the base's control needs is withdrawn from that control, a run each, and the base
   has to fail. A service Lictor starts is withdrawn from the control's `needs`; one it doesn't
   start, from its `needs` and from its environment, with every other one that shares a variable
   with it. The base that passes, or only skips, without a service is ✗ `config`; one Lictor
   doesn't start is still up, so the text says its variables were withdrawn and that a test may
   reach it without them, which the person tells in `base.uncovered`. A case that
   waits for a scenario (ADR-0026) doesn't count.
3. **What can't be known is a warning, not a pass**: a run with no report, or a service from
   outside that names no variable. What the person leaves in `base.uncovered` is told with its why.
   It excuses a service, never a point nobody entered.
4. **An observation is remembered by commit; a verdict never.** The key holds everything it
   depends on, and what is kept is what each test entered by, so changing a literal runs only the
   greens it newly names. The observations of the greens and of the base are kept together, and
   only if between them every point was seen. What a service proves isn't kept: it depends on the
   services too, not only on the commit.
5. **A failure that is the machine's says nothing of the base.** A service from outside that
   wasn't withdrawn and doesn't answer is exit 40, as in any verification (ADR-0031).

## Consequences
- With N groups of services, `doctor` and each new run pay N runs of the base, plus one of the
  greens that name a point and one of the base the first time in each commit. The rest
  of the greens cost one more only where a point would otherwise be ✗: remembered if one of them
  enters it, repeated if none does. A resume pays none.
- A project with neither `entry_points` nor `base` has no run, line or field of this. One with
  services alone isn't told it has no base.
- A project that already works with Lictor adopts `entry_points` with nothing else to write, if
  its greens enter by them. One without greens needs a base to declare a point in process.

## Alternatives rejected
- A base required by `entry_points`: more than the verdict needs.
- Remembering what each service proved, or any verdict.
- A base the agent writes: it would prove what the agent believes.
- Reusing the run of HEAD's controls: no verification runs with the impostor.
