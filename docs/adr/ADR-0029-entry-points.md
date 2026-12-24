# ADR-0029: Entry points are declared, and a green promises the interface its scenario names

## Status
Accepted (2026-12-24), for 0.39.0, after Fable review in three rounds. It goes in by packages: the
configuration and the domain (points 1 and 4, `domain/entry_points.py`), the observation in the
profile's plugin (point 2) and the verdict of the red check (points 3 and 4) complete it as they
close.

## Context
A scenario may say how the project is used: «creates the project with the CLI», «GET /v1/projects
answers 200». Its test could call the domain below that interface and be green, with the command
or the route unwritten. In the first phase of a real project the CLI and the API, 48 % of the
product, were written by hand, under no oracle. The maintainer decided what a green promises
(2026-12-24): the interface the scenario names, when the acceptance runs it in its own process.

Lictor can't tell from the text of a step which call is «the CLI», and it doesn't guess: the
person says it.

## Decision
1. **An entry point is declared by the call that enters it.** `entry_points` in `lictor.json` is a
   list of:
   - `id`, unique, and `form` (`cli`, `http`, `worker`, `ui` or `mcp`), which changes no behaviour
     in 0.39.0. A library declares no entry points.
   - `enters`, a `module:qualified.name`: the function or method, of the project or of a library,
     whose call from a step of the driver is entering. With it the point **runs in process**. An
     object that is called isn't observed: its `invoke`, or a `main` function, is declared.
   - `needs`, instead of `enters`: the services that carry it when it runs **outside the
     process**. Exactly one of the two.
   - `named_by`: the person's literals, of three characters or more without the spaces at their
     ends, since `" a "` is in almost any step. A step **names** the point
     when its text, without the keyword, holds the literal as written, case included, both in NFC.
     Tables and doc strings don't count. Only a When or a Then names one, an «And» or a «But» by
     the kind it takes; a Given never does. The same literal may be of two points.
   - `how`, up to 1,000 characters, for the driver.

   Lictor doesn't check which command or which route: it proves that the step went in through
   `main`; that the `argv` is the one written, a person reads.
2. **The impostor of the interface observes the entries**, only in its control runs, altering
   nothing. The profile says it can (`oracle.interface_impostor.entries`; only `python-uv`). In
   every other run, and in every verification, nothing of a library is wrapped. An entry counts
   for the step in progress, also from a fixture that step asks for or from a thread it starts;
   outside of any step it is `-1` and counts for none. Each test says its entries, the last step
   that began and what became of each `enters` (`envuelta`, `fija`, `sin_nombre`, `sin_cargar`).
   How it does it without changing what else it reports is ADR-0011's amendment for 0.39.0.
3. **One observation, in three places, and only over the tests that need it**: the red of a fresh
   driver (a verdict), the end of the run (it only informs, about the steps the red didn't reach),
   and `doctor` and a new run (the greens of HEAD that name a point in process). Never the whole
   acceptance. What was observed on HEAD is remembered by commit as facts, never as a verdict.
   Without points in process, or with a profile that doesn't observe, nothing of this happens and
   every result is `sin_medir`.
4. **The verdict, for each When or Then that names a point in process** (`entry_outcome`):

   | Step | Fact | Result |
   |:--|:--|:--|
   | any | its index is past the last step that began | `sin_observar` |
   | When | it entered one of the points it names | `entra` |
   | When | it began and entered none of them | `por_debajo` |
   | Then | it entered one of them itself | `entra` |
   | Then | it didn't, and an earlier When or Then of the test entered one of them | `entra_antes` |
   | Then | neither it nor any earlier one | `por_debajo` |

   - A step that names several points is met by one. An entry from a Given or outside of any step
     meets none.
   - The test keeps the worst of its steps: `por_debajo`, `sin_observar`, `entra_antes`, `entra`.
     It is `sin_nombrar` when no step names a point, `fuera` when they name only points outside
     the process, and `sin_medir` when nothing observed it. Of a test that names both, those in
     process are judged and the others told: a step that names only points outside is `fuera`.
   - Only `por_debajo` is a verdict, one the driver can fix. `sin_observar` rejects nothing.
   - Only what is named is judged. Asking every scenario for an entry point is another rule; how
     many name none is measured.

`base`, the person's tests that go through the project's plumbing without a scenario, is declared
beside them and always optional: `control`, the JUnit control that blocks and runs them in a run;
`paths`, where they are, which neither the agent nor the driver writes; and `uncovered`, what they
leave out, with its reason. How it is proved is another decision.

Both are facts of the project: a profile that declares either doesn't load. They are in the
fingerprint, but for `base.uncovered`, which only reports read; a project that writes neither
keeps its own.

### When it is observed, and what it changes

1. **In the red, a run of its own** in the control of the interface's impostor, over the new tests
   whose steps name a point in process, before the stubs' impostors. The entry points can't be
   read from a run that alters something, nor from the red itself, whose tests stop at the first
   stub. It is the control of the Given values too, so an accepted driver runs as many as before.
2. **`por_debajo` rejects** as `entry_point` (ADR-0025, amendment for 0.39.0). A green then
   promises the interface its scenario names.
3. **What the red didn't reach is observed at the run's end**, once over HEAD, for the greens only.
   It informs and changes neither a green nor the exit: the driver is sealed and there is nobody
   left to correct it in that run. One that couldn't run (the environment had changed, or a
   service Lictor doesn't start didn't answer, ADR-0031) ends the run with 40 and writes nothing,
   so a resume observes it.
4. **The probe reads its own control**, and calls `invalid` a new test beneath its point.
5. **A test the interface saw no call of, but seen entering**, is for a person (`a_traves`): the
   call belongs to a library the trace doesn't alter.

## Discarded
- **Observing over the finished code only**: it would come after the driver is sealed and paid for.
- **Rejecting at the run's end**: a quarantine nobody in that run could get out of.
- **Tags such as `@entrada:cli`**: a scenario may enter by two places, and Lictor refuses every
  tag that isn't the ID.
- **A regular expression of Lictor's over the text**, or the driver declaring where it enters with
  nobody checking it.
- **Declaring the library instead of the call**: a 404 in the red would leave no trace.
- **Altering the answer at the boundary**: it is the piece that comes next, with its own design.

## Consequences
- A person declares the call their tests make, not only the framework: a wrong `enters` would
  reject right tests, so each one must be seen entering on HEAD before a run spends anything.
- A literal may match by chance. `doctor` shows what each one names before anything is paid.
