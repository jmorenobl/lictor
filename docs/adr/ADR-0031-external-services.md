# ADR-0031: External services are probed, never started; what Lictor can't see from a step goes to a person

## Status
Accepted (2026-12-24), for 0.39.0, after Fable review in two rounds. It goes in by packages: this
one decides the service Lictor doesn't start. What a step reaches outside the process, and why a
person asserts it, completes it when its package closes.

## Context
A service of `lictor.json` was always Lictor's (0.38.1): started in each clone, on ports of its
own, and stopped with it. Some can't be: an installation already deployed, a sandbox of a third
party, a database too big to start per command. In a real project the person wrote a `start` that
did nothing and slept, so that Lictor would accept a server of theirs, and every fall of it
counted as a failure of the attempt that was being verified.

Lictor can't know what such a service executes. It can know whether it answers.

## Decision
1. **A service says who starts it.** `external: true` is a service of the person's: with `ready`,
   and without `start`, `stop`, `reset`, `stateless`, `detached` or `ports`, each of which is
   refused at load with why. Without it `start` is required: a missing `start` is never read as
   `external`. `env` names the variables that say how it is reached. Each one must be in
   `verification.inherit`; Lictor names them and never writes a value.
2. **Lictor only probes it**: its `ready`, before each command that needs it, before any service
   of Lictor's starts for that command, and again after it. It is asked as any verification
   command runs, with no guard, no port and nothing to stop.
3. **It has two uses, and they aren't worth the same.** As a dependency of the code (a sandbox, a
   database), the greens stay the commit's. As the deployed product, what answers may not be the
   commit: a new scenario whose test only enters through it can't turn green, and what is met
   there already is a person's to assert. Lictor doesn't guess which one it is: `doctor` says
   both, and the report counts the greens and the assertions verified with one.
4. **Its silence is the machine's, and who pays depends on whether it had answered**
   (`unanswering`):

   | It had answered in this verification | When it is silent | The candidate | Result |
   |:--|:--|:--|:--|
   | no | before a command | any | `pause`: 40, nobody pays |
   | yes | after a command that passed | any | `note`: it is counted, and the result stands |
   | yes | after a command that failed, or before the next one | none, or one that hadn't left it silent | `remember`: 40, and the state keeps the service and the candidate's tree |
   | yes | the same | the same tree and the same service as the last time | `fail`: the attempt is spent |

   The memory is of a tree, not of a scenario: a new attempt starts from nothing. Any verification
   that ends without this pause clears it; `pause` leaves it, since the person hasn't brought the
   service up yet. HEAD, with no candidate, never fails for this.
5. **Of several sessions, the gravest decides**: `fail`, `remember`, `pause`, `note` (`gravest`).
   A red check opens one per run, some side by side. The run that takes the service down says
   `remember`, and the one that starts next finds it down and says `pause`. Were the first one
   read to win, a driver that takes it down each time would never pay. For the same reason a
   silenced run doesn't cut its batch. And a service that answered an earlier session of the same
   verification had answered (`answering`): the acceptance that passes and takes it down is told
   by the next session, the second run of what waits, the one after Lictor's fix or the red's.
6. **A pause repeats the verification, not the call.** The run goes on at the same node over the
   same tree, with what the last call had left. It isn't a rejection: it records none, spends no
   attempt and leaves nothing to repair. If git lost the tree, the call is repeated uncounted.
7. **Outside an attempt it is 40**, "couldn't run": `doctor`, a run's start, the controls of the
   run's end, `check` and `register`, but only when nothing else fails. With a failure of the
   project's own the code is the one that failure had. A service of Lictor's that doesn't start is
   still the project's to fix, with 10. The observation of the entry points at the run's end isn't
   among them: it only informs, so one kept untold is a `problem` and the run goes on (ADR-0029).
8. **The journal names it**: `external`, with its ids, in `verify.finished`, `driver.measured`,
   `scenario.green` and `scenario.asserted`. There is no trailer: `acceptance.needs` and
   `services` are in the `lictor.json` of the same commit, which already says it.

## Discarded
- **A `start` that does nothing**: the fall of a server nobody of Lictor's started would go on
  being the attempt's failure, and it would be told as started.
- **Always pausing**: an attempt that takes the service down every time would never be told so.
- **Spending the attempt at the first silence**: one fall of a network would cost scenarios.
- **Telling one of the two uses by a key of its own**: the person would declare what Lictor can't
  check, and it would read as a guarantee.
- **A trailer in the commits**: it repeats what the commit already holds.

## Consequences
- What the external service executes may change during a run and nothing says so. A `ready` that
  asks for the version deployed is the person's way to see it.
- A `ready` that runs project code can be broken by the attempt itself. It looks like an outage:
  the first time pauses, and only the second one, with the same tree, spends the attempt.
- A candidate whose last command passes and leaves the service down is green, and the next
  verification pauses with nobody to blame.
- With `acceptance.parallel` above 1 the runs share it: `doctor` says so.
