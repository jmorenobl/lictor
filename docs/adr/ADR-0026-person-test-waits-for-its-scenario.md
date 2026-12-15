# ADR-0026: A person's test waits for the scenario that brings its piece

## Status
Accepted (2026-12-10), after Fable review (three rounds). It went in 0.34.0. Point 6 is an
exception to ADR-0011 and to ADR-0025, point 1, for the case it names only.

## Context
In a real project, what the person required without a scenario was lost or passed empty. Unit
tests asked in `hints` were never written and the run ended green, with a silent report (S32).
Tests written in an attempt that went to quarantine were never asked again (S73). The person's
own tests, written outside the agent's reach, guessed from the piece's existence whether to run:
they passed without checking anything when the agent named the piece otherwise (S73, S77: 101
«passed» with the piece unwritten), and a `NotImplementedError` of one branch read as a stub.
Skipped instead and held to `max_skipped: 0`, they failed `lictor check` through the whole
preparation without saying it was expected (S77). What worked once was tying the requirement to a
scenario in the prose of `hints` (S32, seventh run). A skip that isn't required to be zero lets a
piece that never came pass (S33), which `max_skipped` covers in `lictor check` and must keep
covering.

The common thread: the person's test has to guess whether its time has come, and it guesses wrong
both ways.

## Decision
1. **Lictor tells every control what is due.** Every command of a control runs with
   `LICTOR_DUE`, the IDs of the scenarios that must already be met, sorted, separated by one
   space; the acceptance never gets it. In an attempt they are the run's greens (also those green
   at load, never the scenarios left to assert) and its scenario; in a refactor and on the
   driver's commit, the greens; on HEAD before the run, the greens git has for HEAD's
   specification, as the run reads them, also in a shallow clone. `lictor check` takes them from
   the history of the revision it verifies (`--rev` changes only that list), and in a shallow
   clone, which doesn't show the greens, sets no variable and says why. Empty is not absent: in
   the first run the variable is there and empty, so every test that waits skips; without it every
   test runs, as in the project's CI. Every agent (the driver, the implementer, the refactor) gets
   the list of the verification that judges it, so its own test command gives what Lictor's does;
   the backend sets or removes the variable, never inheriting the caller's. The fixes of
   `agent_fix` and the measure of the API base don't get it. More scenario IDs than one variable
   holds (128 KiB on Linux, about 12 000 scenarios) stop the start before anything is spent. Each
   record of a JUnit control keeps the hash of the list it ran with; other controls leave none.
2. **The mark says what a test waits for.** A skipped case of a JUnit control whose reason
   carries `lictor: espera a <ID>` waits for that scenario; only free text may follow, after a
   colon. The reason is read from the skip's message or its text (a whole module's skip says
   `collection skipped` and has the reason in its text). A case is named by its class name and
   name, all a JUnit report gives. A mark on an expected failure, which the report also gives as a
   skip, or one that names no scenario or more than one, is invalid.
3. **When it fails.** A case with the mark fails its control, with the control's mode, when its
   scenario is due (it skipped without reading the variable, and the text says the fix is in the
   test, not the code), when it is no scenario of `features/` or was retired, and when the mark is
   invalid. A case that waits and isn't overdue is no skip for `max_skipped`; a skip without the
   mark is still a skip (S33). The mark is judged in every JUnit control, but only the blocking
   controls of `attempt` hold a green or are told to an agent: a measuring one blocks nothing,
   and a `check` one doesn't run in a run.
4. **Who hears it.** The run keeps the cases that wait (`person_waits`, by scenario, each with its
   control, class name and name), found by the blocking controls on HEAD before the run and
   updated by each accepted verification, in its checkpoint. The implementer of a scenario hears
   the tests that wait for it, by class name with their control: they must pass, it can't change
   them, and a skip of them is a failure. The driver hears the class names that wait for the
   scenarios it writes, bounded, since it fixes the interface's names and the seal won't let them
   change; that list stays out of the prompt budget's worst case. A quarantine of a scenario a
   test waited for says that test never ran before it, and the exits 10, 11 and 30 name, under
   each scenario not green, the tests that wait for it.
5. **No green without its implementer takes a waiting test along unrun.** Before a scenario a
   case of a blocking JUnit control of `attempt` waits for turns green without its implementer (a
   collateral of an attempt or a refactor, one reopened, a collateral or one already met at the
   seal, one the interface proves or a person asserts at the end, and `lictor register`), Lictor
   runs those controls again over the same commit, in a clean clone inside `IntegritySnapshot`,
   with the list of the verification that accepted them plus exactly the candidates still
   accepted. A candidate is green only if that run passes whole, with at least one passed case
   for each test that waited for it: absent proves nothing, so a module that doesn't load (the
   piece missing or named otherwise) or a project that stops at the first failure proves no
   candidate. A failure is attributed by the marks of the cases that fail or are missing, and their
   candidates are dropped; one no mark attributes drops them all. The run is repeated with the
   rest until one passes or none is left: at most one pass per candidate. At the seal it runs the
   blocking controls where those tests wait, also those with `"driver": false`, which the driver's
   commit skips. `lictor register`, which has no run state, first runs those controls with the
   list alone to find the tests that wait; one there that can't be judged (a crash, a timeout,
   no report, a module that didn't load) refuses the registration, since a test that waits in it
   wasn't seen.
   - What the tests say there never rejects the attempt or the seal; a change of the run's state
     (`L0-estado`) or of its environment (`L0-entorno`) does, as under any command that runs the
     project's code. Inside that run a case that skips again with the mark holds its candidate
     instead of failing its control.
   - A candidate held stays pending, and its implementer hears its tests. One whose attempt then
     has nothing to write (`L0-sin-cambios`) goes to quarantine saying the second run couldn't
     prove what the tree already met.
   - At the end of the run, a test to assert or one the interface would prove that the second run
     holds is `waited`: nobody will implement it in this run, so nobody is asked about it, and the
     run stops with 10, telling to tie the test to another scenario or to make the driver again
     with `--new`. `lictor register` stays all or nothing: a `waited` test refuses it, sending to
     `lictor run`, whose implementer can make the test pass.
   - Each run leaves its reports in a folder of its own under the step; what no control executed
     reads them. `verify.finished`, `driver.sealed` and `driver.checked` keep its candidates, the
     hash of its last list and what it held and why; so do the events of a green the probe at
     the end or `lictor register` lets through, for the scenarios it proved.
6. **A scenario held back from «already met» is implemented without a red**: what's missing is
   what the person's test says. This is an exception to ADR-0011 and ADR-0025, point 1, for that
   case only.
7. **`lictor check`.** With work open (a scenario of `features/` without a green in git), the
   cases that wait for a scenario not green are information per control and don't change the exit
   code; the overdue ones fail. With work closed every ID is due, so every test runs and none can
   wait. A shallow clone runs them all.
8. **The end of a run changes nothing else.** No mark waits for the end of the run; its exits and
   the pause for a person's assertion keep their precedence.

## Consequences
- What a person requires without a scenario is checked in the attempt of the scenario that brings
  it, and survives that attempt's quarantine: the test stays the person's.
- A person's test no longer guesses: it runs when Lictor says its scenario is due, and Lictor
  checks that it did.
- A collateral or an already-met scenario a person's test waits for costs one more run of the
  blocking controls, never an agent call, unless the test fails; then its implementer is called.
  One held stays a candidate, so each accepted verification before its implementer's turn runs
  those controls again over its new tree: as many runs as such verifications, not one.
- `max_skipped` keeps closing the work in `lictor check` (S33). `lictor check` now reads git's
  history to know what is due, and a shallow clone runs every person's test.
- The run's state has `person_waits` and `person_held`; `status --json` gives `person_tests`, and
  `report.md` a section «Tests de la persona».
- The pattern depends on the JUnit report keeping the skip's reason. The `python-uv` skill shows
  it; the `generic` one says it is not verified for its reporters.
- Prose decisions are still not verified; the skill teaches to write them as a scenario or as
  such a test, tied to the scenario that brings the piece.
- Waits don't chain. A skip that covers many cases (a whole module's, or a shared fixture's)
  waiting for A hides any case inside that would wait for B: the report says only that they
  wait for A. If B turns green without its implementer before A is due, no test is seen waiting
  for B and it goes green with that test unrun; when A's turn comes the test runs and its
  failure falls on A's implementer, and if A goes to quarantine or isn't in the run, B stays
  green unchecked. Lictor can't see it from a JUnit report, so the skills ask for one awaited
  scenario per test or per module.

## Not decided here
A mark that waits for more than one scenario; a person's test that waits for the end of the run;
proving the pattern with the reporters of `generic` (a repro case with `gotestsum` first); and
telling `doctor` which controls carry marks, which it can't know without running them.

## Note (2026-12-15, 0.37.0): the mark kept by `generic`'s reporters

Not an amendment: the decision doesn't change. Of what «Not decided here» left open, the mark is
now proven with the reporters of `generic`, at the level of the report rather than by a repro
case of a whole run. `tests/integration/test_person_marks_reporters.py` (marked `toolchain`)
runs a rule's test in Go under `gotestsum` (1.13.0) and in Node under `node --test`, and reads
their JUnit with Lictor's reader: with its scenario not in `LICTOR_DUE` the case is skipped and
reads `Waits(<ID>)`; with it due, or without the variable, it passes on code that meets the rule
and fails without a mark on code that breaks it, and the rule reaches what the retry reads. The
`generic` skill now offers the pattern with that check. The rest of «Not decided here» stays open.
