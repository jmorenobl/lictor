# ADR-0025: The driver is judged per test, and a person asserts what Lictor can't prove

## Status
Accepted (2026-12-09), after Fable review. Amends ADR-0011 (supersedes its decision 5), ADR-0004
(point 3) and ADR-0006 (`lictor register`). It went in 0.33.0, first as an amendment of ADR-0011.
Reopening a sealed driver inside a run is left to a later decision (see «Not decided here»).

## Context
Across ten milestones of a real project, driver calls that never sealed cost about 24 $, 23 % of
all the spending. The red check was all or nothing: it stopped at the first phase that rejected,
and one scenario the interface's impostor couldn't prove rejected the whole driver (ADR-0011,
decision 5), finally when no retry could change it. In the ninth milestone the second attempt had
33 of 34 tests accepted and one scenario the code already met (`solo_el_valor`); the run stopped
with 10, the scenario was registered by hand, and two more runs (8.22 $ of driver) rewrote the same
driver. A scenario registered before the run had no test, and the next driver could not write it,
because it counted as green. Every retry also started from HEAD with only the condensed error: an
attempt rejected for one `skip` mark rewrote 78 tests.

## Decision
1. **The red check judges each pending scenario's test** (`domain/driver_verdict.py`):
   `accepted`, `unchecked`, `to_fix` (a problem of its red, a step with no definition, a stubs'
   impostor's rejection, a kept stub, a fixable outcome of the interface) or `to_assert` (it passes
   and no retry changes what Lictor can tell: a final outcome of the interface, no interface
   impostor in the profile, a reopened scenario that passes with a fresh driver). The verdict
   comes from the cause alone, never from the attempt. What concerns the whole driver (the L0
   gates, a crashed or unmapped acceptance, tests of no scenario, a blocking control, a green that
   no longer passes, an impostor run that told nothing) is judged as before and stops the phases;
   otherwise they go on for the tests still in play. The rejection's text lists each test with its
   cause, the regressions of what the previous attempt accepted first, and `driver.rejected` and
   `driver.sealed` record each test's verdict and kind. The kinds `sin_prueba` and
   `especificacion_cambiada` are gone.
2. **What the judgement leads to.** A whole problem or a `to_fix`, with attempts left: another
   attempt. With none left: 10, as before; nothing is sealed with a test Lictor found invalid.
   Neither: the driver is sealed, and the `to_assert` scenarios are excluded from the run
   (`excluded`, a state field that replaces 0.32.0's `held`, with `held` winning when an ID has
   both reasons). A `to_assert` never costs an attempt.
3. **What wasn't proved travels with the seal.** `seal.json` names the scenarios sealed without a
   proof (`unproved: {sid: kind}`). A red check of a sealed driver registers a pending scenario that
   passes only if the seal doesn't name it; one it names is `to_assert` again, and one it names
   that fails is judged as any pending scenario. This replaces ADR-0011's decision 5, «nothing is
   registered unless every one is proved»: what decision 5 protected, an unproved test sealed and
   later turned green, is protected by the seal itself, in this run and in any later one that keeps
   it, and the rest of the driver no longer pays for it. ADR-0004, point 3, reads «its test was
   proved when it was sealed, except those the seal names as unproved».
4. **A scenario Lictor can't prove waits for a person at the end of the run.** When nothing else is
   pending, a node of its own (`assert_scenarios`) runs the whole acceptance on HEAD in a clean
   clone and finds each of those scenarios' test by its ID. It registers any the interface now
   proves (an empty commit with `Lictor-Proof: interfaz` and `Lictor-Run`), stops with 10 without
   asking for one whose test fails, is missing, can't be told apart from another's or doesn't
   check the result, and pauses with 11 for the rest (`awaiting_assertion`); a reopened scenario
   never goes through the impostor and always asks. Until then each verification guards their
   tests as it guards the greens: a candidate that breaks one is rejected. The person answers with
   `lictor run --branch <name> --assert <ID>…` (with `--yes` without a terminal) or `--no-assert`;
   the orchestrating agent never answers for them. The answer is recorded in the journal before
   the checkpoint and is idempotent, as the conflict's decision of ADR-0004 (0.32.0). An asserted
   scenario is committed by a node of its own (`commit_assertions`) with `Lictor-Asserted-By` and
   `Lictor-Run`, and its body records the test, the commit it passed on and why the interface
   couldn't prove it; one not asserted stays pending and the run ends with 10. The resume guard
   accepts those two empty commits on the anchored head only with their node pending and only
   naming what the checkpoint allows.

   Exit 11 here means «a person decides», not a contradiction (ADR-0004, amendment for 0.32.0).
   A run that ends with tests not asserted exits 10 only when nothing gives 11 or 30 first; those
   exits name them. The two exits differ because their scenarios do: a held scenario (11) waits
   because its specification is in doubt, and only a person can settle it; a scenario not asserted
   (10) has a specification nobody doubts, and what's missing is a change in the project (a test
   Lictor can prove) or a person who decides later, in another run or with `lictor register`.
5. **`lictor register` asserts a test, not only a scenario.** It runs the same check on HEAD:
   it registers what the interface proves, asks to assert what it can't, and refuses a test the
   interface shows doesn't check the result, a scenario with no test (pointing to `lictor run`), a
   failing one or an ambiguous one, all or nothing. As the pause does, it takes `--yes` to confirm
   without asking. Its commits carry `Lictor-Run: register-<id>`. The pause and `register` share
   one use case (`AssertScenarios`).
6. **An implementer that declares the sealed driver defective** sends its scenario to a
   quarantine of its own, `driver_declarado` (exit 30, not 11), with the paths it names and the
   remedy: integrate the run's branch, fix the driver in the checkout without touching the
   scenario, launch `lictor run --new`.
7. **(Second part of 0.33.0) A retry repairs its attempt.** The next call works on a copy of the
   rejected attempt's tree, not of HEAD, and hears which scenarios were accepted, which accepted
   tests its change broke, and what to fix. An attempt during whose judgement the run's state or
   the verification environment changed (`L0-estado`, `L0-entorno`), one identical to HEAD, one
   whose copy couldn't be read or one git no longer has whole starts from HEAD, and the prompt
   says so; it then asks for the tests left to a person to be written again, never kept. The L0
   gates still cut: a tree L0 rejected gets no red check, and its repair hears only what L0 found;
   what was accepted, and the regressions, are the last judged attempt's. The judgement of each
   attempt is whole and from scratch; «accepted» in the prompt is information for the agent,
   never a kept verdict.

## Consequences
- In the evidence, points 1–5 alone would have saved about 9.2 $ of driver calls: 6.98 $ of the
  24 $ lost, plus the call that sealed in the ninth milestone's third run, which would not have
  existed; the repair of point 7 may save 2.6–3.9 $ more, which its measurement in
  `lictor.driver.measured.v1` will tell.
- A rejected attempt's red check runs more: the impostors judge the tests the red accepted even
  when it rejected others. It costs minutes of acceptance; it saves an attempt spent finding the
  next problem.
- A sealed driver may hold tests nothing proved. No node picks them and they are never a
  collateral green, but every verification guards them as it guards the greens, and the
  implementer's and the refactor's prompts name them: code that already met a scenario is not
  broken in silence. The seal keeps naming them until a person asserts them or a fresh driver
  judges them again.
- A run may end paused for an assertion, after doing everything else. The graph has 16 nodes;
  `status` and `status --json` tell the pause (`awaiting_assertion`) and what a person asserted
  (`asserted_by_person`), and the report tells an asserted green from one registered by hand and
  from Lictor's.
- A held scenario and one not asserted end the run differently (point 4): 11 asks a person about
  the specification, 10 says the specification stands and the project or a later decision has to
  supply the proof.
- `register` needs the verification environment (exit 40 without one) and runs the acceptance.
  Adopting code that already meets its scenarios goes through `lictor run`.
- The 0.32.0 state field `held` becomes a reason of `excluded`, and so does the key of
  `status --json`; no checkpoint of an earlier version is resumed.

## Not decided here
Reopening a sealed driver inside a run when the implementer finds it defective (S68), with a second
seal mid-run; letting a fresh driver change the greens' driver, with the greens it reaches proved
again by the interface's impostor; a warning for a Then no implementation can meet (S69); and
whether `--conflict amend` returns.

## Amendment for 0.36.0 (2026-12-15): HEAD's driver is judged before any agent writes one

A fresh driver is one not sealed in this worktree, whoever wrote it.
When no green is reopened, nothing is retired and HEAD's driver files name every pending
scenario (a hint that only picks the cheaper path and decides no verdict), the first judgement
is of HEAD's driver, with no agent call (attempt 0, outside `max_driver_attempts`). It is a
fresh driver's judgement, whole and from scratch (point 1): the previous worktree's `unproved`
is neither read nor needed, since git holds no green for those scenarios. A rejection leads to
point 7's repair, whose copy is the judged driver; a green that fails on HEAD stops the run
with 10. Attempt 0 reads no scenario for conflicts, and proves nothing more of the greens'
tests than any fresh driver does (see «Not decided here»); the driver files changed since the
last commit of a run are told at the seal.

Point 7 changes for a base identical to HEAD: after attempt 0 there is no tree of its own, and
the copy of HEAD *is* the attempt to repair. Its prompt says the copy holds the project's driver
Lictor already judged, asks to repair it, and keeps the tests left to a person as they are, as for
any copy that holds its attempt. A copy identical to HEAD after an agent's attempt still starts
over, as before.

Nothing retired is also a condition of correctness, not only of cost: a driver taken from HEAD as
it is gets no driver commit, and only that commit says which greens were retired
(`Lictor-Retired`). With no driver commit, the seal names HEAD's commit and puts no public name
down to it (HEAD may be a person's commit or a merge). ADR-0004 (point 3) and ADR-0011 don't
change: the impostors judge exactly the new pending tests, and nothing is registered on a seal
that didn't judge it. Encina's two `--new` runs with the tests already in HEAD would have saved
their first driver call (0,23 $ and 0,33 $, 1 min 30 s and 1 min 55 s), which changed no file;
in both the red then rejected HEAD's driver, so the repair call stays. Most of the time went to
the red check's runs alone, which ran the whole acceptance (the plugin of `oracle.targets`
selected by marks a project's `pytest_bdd_apply_tag` had removed): a separate fix.

## Amendment for 0.38.1 (2026-12-16): an assertion is answered at a terminal

In the real pass of 0.37.0 the orchestrating agent asserted a scenario with
`--assert <ID> --yes`, without a terminal. It wasn't looking for a gap: Lictor told it to, twice
(the pause said «with `--yes` without a terminal», and the refusal without a terminal said to
launch it again with `--yes`), and the skill said it a third time. The commit, the event and the
report then said «a person asserted», with git's identity, and nothing said that nobody had
answered a question. Lictor asserted as a fact what it can't know, and its only check, whether
the input is a terminal, was skipped by the option it recommended.

**What Lictor knows.** It can't authenticate a person: neither git's identity, nor a terminal, nor
an environment variable proves who decides. What it observes is how the answer arrived: someone
answered the question at a terminal. That is what it records, and all it states.

1. **An assertion is answered at a terminal.** `lictor run --assert` and `lictor register` show
   what is asserted, test by test, and ask «¿Lo afirmas?» on stderr. Without a terminal in the
   input they don't assert: exit 10, nothing written, and the pause goes on.
2. **`--yes` no longer asserts**, with a terminal or without one. It replaces «(with `--yes`
   without a terminal)» in point 4 and «it takes `--yes` to confirm without asking» in point 5.
   The option is still recognised, hidden from the help, so that an agent with an older skill
   hears why (10 and the reason) instead of «no such option». One rule with no cases where the
   command would assert: there is no way to assert without answering. Where it wouldn't (with
   `--no-assert`, or with nothing to assert) the option does nothing and isn't refused: refusing
   it there would add exits of 10 that defend nothing. `--no-assert` asserts nothing, needs no
   answer and doesn't change.
3. **The record says the fact.** The decision carries `via` (`terminal`); `assertion.decided` and
   `scenario.asserted` keep it; the commit carries `Lictor-Asserted-Via: terminal` beside
   `Lictor-Asserted-By`, and its subject says «afirmado en un terminal». The texts say «afirmado
   en un terminal, con la identidad X», never «la persona afirmó». A green with
   `Lictor-Asserted-By` and no `Lictor-Asserted-Via` is told as «afirmado con la identidad X; sin
   registro de cómo (anterior a la 0.38.1)»: Lictor neither rewrites it nor judges it. A decision
   that asserts without saying how is no decision: the run pauses again. The resume guard still
   looks at `Lictor-Asserted-By` alone. `status --json` gives `asserted: [{id, by, via}]` in
   place of `asserted_by_person`.
4. **No text of Lictor teaches `--yes`**, and a test holds it over the sources and the skill. The
   pause speaks to whoever reads it, most often an agent: «Si eres un agente: no respondas a esta
   pausa; enséñale esto a la persona y espera». The skill tells the agent to prepare the command
   and wait for the person to launch it at their terminal.

**What this doesn't settle.** A terminal is not a signature: an agent with a pseudo-terminal can
answer. Under the premise of an agent that makes mistakes and doesn't look for gaps, what is
needed is that the default way can't be taken by accident and that no text teaches it; the report
says «Lictor registra cómo llegó la respuesta, no quién la dio». The decision on a sealed conflict
(`--conflict`) has the same «never the orchestrating agent» and no confirmation; it creates no
green Lictor didn't prove, and stays out of this amendment. The same `via` would fit it as is.

**An assertion without a terminal that the project allows** is decided in the amendment for
0.38.2, below.

## Amendment for 0.38.2 (2026-12-17): an assertion without a terminal, where the project allows it

The amendment of 0.38.1 left one question to Jorge: may a project allow an assertion that nobody
answers at a terminal, as he had delegated it by word to the orchestrating agent in aip-runner?
He answered yes on 2026-12-16 (`.audits/qa/0.38.1/p7-hallazgos-decision.md`, «Respuesta de
Jorge»): allowed in `lictor.json`, and every green it makes marked as asserted without a
terminal, never as asserted by a person. A delegation that exists by word and leaves no trace is
worse than one written in the project and marked on each green.

**What it amends.** Point 2 of the 0.38.1 amendment («there is no way to assert without
answering») and its point 4 («No text of Lictor teaches `--yes`») hold from now on **without the
key**. The decision's «the orchestrating agent never answers for them» becomes «unless the
project allows it, and then marked».

1. **It is allowed in a commit.** `"assertion": {"unattended": true}` in `lictor.json`, false by
   default, a strict boolean: `"yes"` or `1` neither loads nor allows. No profile can declare it.
   It is read from the `lictor.json` of a commit, never from the working tree: for
   `run --assert`, the commit the run started from (`started_at`); for `register`, HEAD, read
   once before anything is registered. So the delegation is in the project's history before
   anyone asserts, and a run can't gain it halfway: it counts in the next run started from a
   commit that has it. A file that doesn't say a valid `true` allows nothing. Removing it works
   the same way: a run already started keeps what its commit says; `lictor retire` or a new run
   is how the person withdraws it. The key stays out of `config_fingerprint`, the one exception
   that does change what a green means: the other exclusions don't change what a green proves,
   and this one is left out because it is never read from the tree a resume compares, only from a
   commit that can't change under the run.
2. **The key allows; the option asks.** With the key, `--yes` asserts without asking, with or
   without a terminal, and the record is `unattended`: nobody answered a question, and that is the
   fact. Without `--yes` an assertion is still asked at a terminal, and refused without one.
   Without the key, `--yes` is refused as in 0.38.1. The four cases are one pure function of the
   domain, `confirmation(terminal, yes, unattended)`.
3. **The record says the fact.** `via: unattended` in `assertion.decided` and
   `scenario.asserted`, `Lictor-Asserted-Via: unattended` on the commit, subject «afirmado sin
   terminal», and in every text «afirmado sin terminal, con la identidad X». The report's table
   says «verde (afirmado sin terminal)», a section of its own lists them apart from those
   answered at a terminal («Afirmados sin terminal (lo permite `lictor.json`)»), from this run and
   from the trailers of earlier ones, with «Un verde «afirmado sin terminal» no lo respondió
   nadie: vale lo que valga la delegación que la persona escribió en `lictor.json`, no una prueba
   de Lictor», and its summary counts them. `lictor status` labels and counts them apart.
   `run.started` carries `assertion: {unattended: true, commit}` only when the start's commit
   allows it, and the run's start, the report beside the level of proof and `status` say so. A
   decision without a terminal counts only where the run's commit allows it: the command line
   refuses it, a resume doesn't count one from the journal, and the graph, which reads the same
   commit, neither records it nor commits it, whatever brings it.
4. **Texts teach it only where it works.** Without the key, every text is 0.38.1's. With it, the
   pause says the person decides «o quien ella delegó», names the command with `--yes` and the
   mark it leaves, and tells an agent to assert only if the person delegated it to them, and to
   check each test first (change what it expects, see it fail, and leave the tree as it was); the
   refusal without a terminal says the same. Lictor checks neither: they are texts. A key written
   in the tree and not in the run's commit, or in a commit the run didn't start from, is named and
   teaches nothing: no text tells anyone to write the key or to commit it, nor names the option.
   The skill and the README don't name it; the test over the sources counts the strings that do,
   one by one.

**What this doesn't settle.** Lictor still can't know who decided: the key says the commit
allows answers that nobody gives at a terminal, and the green says it was one. Nor can Lictor
know who wrote the commit that holds the key: a commit made by an agent allows as much as a
person's. A run can't grant it to itself, since what it commits comes after the commit it started
from; the next run started from those commits would have it: after the person integrates the
branch, or at once for a run started inside the run's own worktree (`lictor run --new` there, or
`lictor run` there once the run has finished, starts from the previous run's HEAD, and an
attempt that changed `lictor.json` where the profile doesn't protect it would have been
committed). No text of Lictor tells anyone to write the key or to commit it. What such a
green is worth is the delegation's, not Lictor's proof, and the report says so. The conflict's
decision (`--conflict`) stays out, as in 0.38.1.

## Amendment for 0.39.0 (2026-12-24): no attempt changes `lictor.json`

It replaces what «What this doesn't settle» of the amendment for 0.38.2 says of the next run: no
attempt can commit a change to `lictor.json`, in any profile
([ADR-0020](ADR-0020-perfil-generico-y-nivel-de-prueba.md), amendment for 0.39.0), so a run
started from a run's commits, inside its worktree or after the integration, doesn't find there an
`assertion.unattended` an attempt wrote. What stays is the limit that isn't Lictor's to close: it
can't know who wrote a commit made outside a run, and one an agent makes in the person's checkout
allows as much as the person's.

## Amendment for 0.39.0 (2026-12-24): the implementer's retry repairs its attempt after a gate that ran nothing of it

Point 7 gave the driver's retry a copy of its attempt; the implementer's kept starting from HEAD.
In a real project two attempts of 67 and 34 turns were rejected at `L0-supresiones` for one
comment each, and doing them again cost 3.78 $ and 3.50 $ of the phase's 58.82 $.

**What it amends.** Point 7 holds for the implementer too, with a narrower rule.

1. **A closed list of gates keeps the attempt**: `L0-supresiones` and `L0-rutas`. Both judge the
   tree by reading it, and the agent has no command that checks them before it ends. Any other
   gate, one added later included, starts from HEAD until someone decides otherwise. The driver's
   rule is the opposite, a list of what doesn't keep it, because its whole attempt is judged by
   the red check.
2. **Not after a control or the acceptance.** They ran the tree, and the agent had the command to
   know: an attempt that didn't converge may have the wrong approach, and starting from it ties
   the next one to it. The journal measures what repairs cost (`agent.started`, `repairs`), and
   that decides whether the rule grows. The same holds when the profile's fix ran before the gate
   (S71): the attempt's code had run by then. After `L0-estado` or `L0-entorno` the tree isn't
   trusted, as in point 7.
3. **What `L0-rutas` discarded leaves the base for real**: those paths go back to HEAD. The rule
   that stops the run when an attempt insists on a path only a person may change keeps its
   meaning: a base that kept them would turn inertia into insistence.
4. **A repair that changed nothing isn't repaired.** A tree that, without what was discarded, is
   HEAD's or the one its copy started from is not handed over again: the next attempt starts from
   HEAD and hears why.
5. **No verdict changes.** What the repair leaves is read against HEAD and passes every gate, the
   clean clone, the controls and the acceptance. The rejected attempt stays spent, and the
   repair is the next one, with its number.
6. **Only the implementer.** The refactor and the consolidation keep ADR-0010's rules.

**Why it lowers no defence.** «Every attempt starts from HEAD» kept an attempt from inheriting
edits nobody judged. Now it may inherit them after two gates that ran none of them, and the tree
that results is judged whole and from scratch: what changes is where the copy comes from, not
what is accepted.

## Amendment for 0.39.0 (2026-12-24): `entry_point`, and every cause of a test in one rejection

[ADR-0029](ADR-0029-entry-points.md) adds a verdict to a fresh driver's test: `entry_point`, when
a step names an entry point and goes in beneath it.

**What it amends.**

1. **It is the driver's to fix**, as `red_rule`: the rejection says the step, its line and the
   call. No constant or altered result is involved, so nothing of the oracle is told by it.
2. **A test is told every cause it has to fix.** Until now it kept one, the first of the table, and
   the next came with the next attempt. Now the entry points are observed before the stubs'
   impostors, those still run, and the rejection joins both: first the cause that stands, then the
   others. The verdict in the journal is still one per test, by the same table.
3. **What no retry can prove yields to what one can fix.** A reopened test that passes with a
   fresh driver waits for a person (`respecified`), unless it goes in beneath its point: then it
   is rejected, and nobody is asked to assert a test that is to be written again.
4. **At the pause and in `register`**, a new test beneath its point is `invalid`, whatever the
   interface proved: a person doesn't assert it, the test is corrected.

**Why it lowers no defence.** Every test rejected before is still rejected. A test the interface
saw no call of goes to a person only when it was seen entering through the point its scenario
names (ADR-0011, amendment for 0.39.0); any other is still the driver's.

## Amendment for 0.39.0 (2026-12-24): what only a terminal asserts

**Context.** The amendment for 0.38.2 lets a commit delegate the assertion. A test that passes with
other values of its scenario (`pasa_con_otro_valor`, [ADR-0031](ADR-0031-external-services.md)) may
compare nothing at all, and only reading it tells.

**Decision.** That kind (`TERMINAL_ONLY`) is asserted only by an answer at a terminal. The question
puts the fact before what is asserted. Three places refuse it on their own, so that no path skips it:

1. **The command.** With the option it asserts the rest and leaves these, each said. If nothing is
   left to assert it exits with 10, writes nothing and the pause goes on: an empty decision would be
   one nobody gave. If the rest closes the pause, the text says that the next run in the worktree
   will ask. `lictor register` registers the rest and exits with 10.
2. **The graph.** A decision without a terminal that names one is no decision, whether it comes from
   the resume or from the journal, and `commit_assertions` commits nothing for it.
3. **The commit.** `commit_asserted` raises `UnattendedAssertionError`.

**Why it lowers no defence.** The two confirmations of 0.38.1 and 0.38.2 keep their tables. This only
takes a kind of test out of the second.
