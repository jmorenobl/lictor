# ADR-0031: External services are probed, never started; what Lictor can't see from a step goes to a person

## Status
Accepted (2026-12-24), for 0.39.0, after Fable review in two rounds. It went in by packages:
points 1 to 8 decide the service Lictor doesn't start, and 9 to 13 what a step reaches outside the
test's process, and why a person asserts it.

## Context
A service of `lictor.json` was always Lictor's (0.38.1): started in each clone, on ports of its
own, and stopped with it. Some can't be: an installation already deployed, a sandbox of a third
party, a database too big to start per command. In a real project the person wrote a `start` that
did nothing and slept, so that Lictor would accept a server of theirs, and every fall of it
counted as a failure of the attempt that was being verified.

Lictor can't know what such a service executes. It can know whether it answers.

The impostor of the interface (ADR-0011) sees only the test's process. A test that reaches the
product over HTTP or by a subprocess calls none of the project's code from its steps, and until now
that was `no_llama`: a rejection the driver could only fix by giving up the service, in a scenario
that may be about it.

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
9. **The signal is what the step's own thread opens or launches.** In the control run, and only
   there, the impostor's plugin listens to the interpreter's audit events for a connection and for
   a process, and notes the step, which of the two and the destination: a host and port, a socket's
   path, or the program's name, never an argument, which may be a secret. Another thread's go
   apart: they are told and decide nothing. A fixture's don't count, as its calls don't.
   **It doesn't say that the destination is the product**, and no text says so.
10. **A test that calls nothing from its When or Then, and opens a connection or launches a process
    from one, is not the driver's to fix.** The scenario's values, which the Gherkin's impostor changes (ADR-0016), only
    describe it:

    | With other values | Result |
    |:--|:--|
    | a value the scenario gives is never read | `ignora_el_valor`, the driver's to fix, as before |
    | the same run didn't end twice alike | `fuera_del_proceso`, and the note says it |
    | one fails by an assertion of a Then | `fuera_del_proceso`, naming the values that do it |
    | none does, and one goes on passing | `pasa_con_otro_valor` |
    | none does, and none goes on passing | `fuera_del_proceso`, saying that nothing tells what it compares |

    A test that also calls the code from a step is judged by the interface, as before. One that
    only another thread, a Given or a fixture took outside is still `no_llama`.
11. **A person asserts it, and it is never proved.** The green is an assertion (ADR-0025), with no
    `Lictor-Proof`. The note says what Lictor saw and what it didn't: that what the test compares
    comes from the code of this commit. If the scenario names an entry point outside the process
    (ADR-0029), the note and the assertion name it: it is what the scenario says, not what the test
    was seen to do. That a connection went to a service is said only of a port Lictor gave it. A
    test beneath a point in process is the driver's to fix first, whatever it opened.
12. **`pasa_con_otro_valor` is asserted only at a terminal**, whatever the project delegates: an
    input, a negation and a test that compares nothing look the same from here, and only reading it
    tells them apart (ADR-0025, amendment for 0.39.0).
13. **A surviving value doesn't reject.** Outside the process there is no trace of which value is an
    input, so of seven tests measured, a veto rejected good ones. `a_traves` and `sin_alterar`,
    which have the same blind spot, keep their result, and their notes name the values too.

**What stops being proved, said here because it is a loss:**

- A test that could have been proved in process, and that the agent wrote with a subprocess, was
  rejected and ended as a proved green. Now it ends as an assertion. No fact tells it from a
  deployment. The note says that a test calling the code from the step would be proved without
  asking, and `report.md` counts the assertions of this kind.
- A test that compares nothing, whose scenario gives no value to change and whose When or Then
  opens any connection, was rejected as `no_llama`. Now a person reads «nada dice qué compara» and
  asserts it or not; where the commit delegates, the option may assert it. With a value to change,
  the same test is `ignora_el_valor` (rejected) or `pasa_con_otro_valor` (a terminal).
- "A person" may be the option without a terminal where the commit delegates it. Not for
  `pasa_con_otro_valor`.

None makes a proved green.

## Discarded
- **`no_llama` with `acceptance.needs` as the signal**: needing a service isn't using it from a step.
- **The declared entry point as the only signal**: a project without one would go on being rejected.
- **Rejecting a test that passes with other values**: it vetoes inputs and negations, measured.
- **The impostor inside the service**: it would be another process's code, in any language.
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
- A service that falls twice in a row for a cause of its own, over the same tree, costs the attempt;
  the first fall never does. Lictor can't tell it from an attempt that takes the service down.
- A candidate whose last command passes and leaves the service down is green, and the next
  verification pauses with nobody to blame.
- With `acceptance.parallel` above 1 the runs share it: `doctor` says so.

- The signal is Python's. A connection a C library opens by itself (a database driver) and a process
  of `multiprocessing` aren't heard: those tests are still `no_llama`, which is the safe side.
- A process of the system counts: `platform.processor()` launches `uname`. The note names it, and
  the person sees that it isn't the product.
- A server in a thread of the same process counts by the test's own connection. That is why no text
  says «another process».
- A new scenario that only enters by an external service can't turn green in a run: no attempt
  changes what is deployed. `doctor` says so.
