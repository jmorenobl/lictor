# Bootstrapping a project: from `features/` to the first `lictor run`

**Status:** under study, 2026-12-04; revised after an independent review on 2026-12-05,
which also answered its open questions. Not a
decision, and not on the roadmap.

The question: a repository holds only `features/` and a context document (`AGENTS.md` or
similar). What would leave it ready for its first `lictor run`, for any stack, not just Python
and Django? The working idea is a skill that guides the bootstrap with the best and latest
libraries of each stack. This note says which part of that is a skill and which part is the
binary, how "the latest" stays current, which new checks would have prevented what went wrong,
and how the bootstrap looks end to end.

It builds on ADR-0015 (the start contract), ADR-0020 (the generic profile and the three classes
of configuration), ADR-0024 (generated paths), ADR-0006 (`lictor register`) and ADR-0011 (the
interface's impostor). Two decisions stand and are not reopened: no agent configures anything
inside `lictor run`, and `doctor` has no checks specific to a framework.

## 0. The evidence

Two real bootstraps of a Django project with MCP and OAuth:

| # | What happened | Cost | When it should have shown up |
|:--|:--|:--|:--|
| E1 | The skeleton and `lictor.json` were written by hand, with the same decisions every time: package manager, framework, acceptance tests, linters, Docker, protected paths | 5–7 min per phase | Never as a cost: these are choices with a known shape |
| E2 | Dependencies the agent can't add were found late: a dev dependency the driver needed, a runtime one the domain needed, and an SDK whose new version had changed its API | exit 10 | Before the base was committed |
| E3 | Infrastructure left in place before the run already met a scenario. The driver was rejected as `sin_prueba` (final), the run finished with 10, and then `lictor register` and `lictor run --new` paid the driver again | 6 min, ~1 $ | Before the run, or at least without a second driver |
| E4 | A `.feature` with an extra tag on a scenario was seen by `doctor` in the target repository, not when it was written | a round trip | When the file was written |
| E5 | Trying the hard flow by hand (OAuth in process) found three things the agent wouldn't have fixed alone: a dependency, a test adjustment and a configuration detail. That knowledge only exists in hand-written `hints` | — | It should be executable, not prose |
| E6 | `uv tool upgrade lictor` doesn't move a pinned version; `lictor report` from the main checkout gives an empty report (the real one is in the worktree) | confusion | — |

E2, E3 and E5 are the expensive ones, and they share a cause: **the base was never exercised
before the run.** Nothing ran the libraries the scenarios need, so a missing or changed one
showed up in the driver; nothing compared what the base already does with what the scenarios
ask, so an overlap showed up in the red.

## 1. What is deterministic, and what needs judgment

The rule is the one ADR-0015 applies: **what is generative proposes; what is deterministic
verifies.** A choice that changes from one month to the next, or that needs to understand the
project, is the skill's. A fact that can be computed from the files, the lock and a run of the
controls is the binary's, and the binary checks whatever the skill produced.

| Step | Who | Why |
|:--|:--|:--|
| Read the context document and the features; ask what is missing | skill | Understanding |
| Choose the stack: language, framework, test runner, linters, the libraries the scenarios need | skill, the person decides | Changes over time, needs judgment |
| Check the versions that exist today, and read the migration notes of a recent major | skill | Live data |
| Create the base with the ecosystem's own tools (`uv init`, `uv add`, `go mod init`, `django-admin startproject`) | skill | The tools encode current practice better than any recipe |
| Write what no tool generates: configuration sections, base fixtures and base tests (§3) | skill, approved by the person | Judgment, small and reviewed |
| Propose `hints`, the code rules of `CLAUDE.md`, `paths.protected`, `paths.generated`, `generators`, extra controls | skill | Judgment over the project |
| With `generic`, also write the oracle's configuration: `acceptance`, `driver_hints`, `banned_patterns`, `verification.prepare` | skill, from a tested example (§4) | `lictor init` writes only four fields; the rest is defence, so it comes from something tested, never improvised |
| Cross the scenarios with what the base already does | skill | Semantic: no binary can tell a login view from a login scenario |
| Validate the features | binary (`lictor features`, new, §5) | Pure parse, already in `doctor` |
| Choose the profile and write `lictor.json`'s defaults | binary (`lictor init --profile`) | Already there |
| Dependencies of the controls, the controls on HEAD, what the controls don't see, proof level, order of the files | binary (`doctor`, already there) | ADR-0015, ADR-0020 |
| Commit, assert what Lictor can't prove, launch the run | the person | Assertions and spending are the person's |

**No new agentic command.** A `lictor bootstrap` that called a model would put judgment inside
the binary, where nobody reviews it, and it would still need the person for every choice. The new
commands are deterministic.

### Is a skill the right shape?

Yes, with three corrections to the initial idea:

1. **The skill doesn't carry "the best and latest libraries" in its text.** It carries choices
   with their criteria, and finds versions live (§4). A skill that names versions is stale the
   week it ships.
2. **Most of the value comes from what the binary checks after the skill.** The skill's output is
   a base; the base is good only when `doctor` has no ✗ and its ⚠ are the expected ones, named
   by the skill beforehand (§3). A bootstrap that ends otherwise isn't finished.
3. **It is a skill of its own, not a section of the current one.** Its limits are different (it
   writes code, runs package managers, reads the web) and it runs once per project, while the
   `lictor` skill runs every day. Same delivery as today: a stub in
   `.claude/skills/lictor-bootstrap/` that prints the installed version's text. `--show` is a
   flag today, so this needs a way to name the skill (`lictor skill --show --name bootstrap`, or
   a second flag). `lictor skill` already works without a `lictor.json`, which is the state of a
   repository with only `features/`. The `lictor` skill's description says «Prepara un proyecto
   para Lictor», so both would trigger: its §1 hands a project without a manifest to the
   bootstrap skill, and the bootstrap skill hands back once `doctor` passes. Its text follows the
   shape of the `lictor` skill: a neutral body, and a part beside each profile and example, since
   `test_no_profile_tool_names_outside_profiles_dir` refuses a tool's name anywhere else in
   `src/lictor`. Its «Límites» line «No escribas tests…» is scoped to the driver and behaviour.

## 2. Profiles today, and the three layers

What exists: one JSON file per profile, `python-uv` (stable, with the whole oracle and the
`survey`) and `generic` (alpha, «resultado leído», no `survey`, no environment of its own). A
recipe for Go, Node and Python without `uv` lives as prose in `generic.skill.md`.

The direction already discussed with the person splits a profile in three layers. None of the
split exists yet:

| Layer | What it holds | Who writes it |
|:--|:--|:--|
| **Core** | Language and test runner: the oracle | Lictor, with its tables of tests and real passes |
| **Environment** | How the verification environment is built from the lock (`prepare`, its variables, its hash), and the facts about the lock | Lictor: small, but it is defence |
| **Stack** | Framework, commands, paths, project configuration | The bootstrap skill, in `lictor.json`, from a tested example |

This note uses the layers only where it says so, and everything it proposes for today is scoped
to the profiles that exist.

## 3. The base is not the application

### The clash with «Límites»

The `lictor` skill says «no escribas tests, ni el driver, ni código de la aplicación». A base is
code. The clash dissolves once three kinds of code are told apart:

| Kind | What it is | Who writes it | What checks it |
|:--|:--|:--|:--|
| **Behaviour** | What a Then observes | the agent, in a run | the sealed driver |
| **Oracle** | The driver and its stubs | Lictor's driver role | the red, the impostors |
| **Base** | The skeleton, its configuration, base fixtures and base tests | the person, with the bootstrap skill, generated by the ecosystem's tools where possible | the controls on HEAD, before the first attempt |

The bootstrap skill writes base and never behaviour:

- It writes only what the person approved, shown before writing. It never commits, never runs
  `lictor run` or `lictor register`.
- **It writes the base tests itself, and shows each one fail once.** Nothing proves a base test:
  the impostors of ADR-0011 and ADR-0012 judge only the driver, so a base test can check nothing
  and still give ✓. Before the person approves, the skill runs each base test with its dependency
  or fixture taken away and shows it failing, then shows it passing. Typing it by hand wouldn't
  make it less vacuous; seeing it fail does. For a protected fixture or a protected base test it
  also says, before approval, that it binds the agent.
- It generates with the ecosystem's tools before writing by hand: `uv add`, not an edited
  `pyproject.toml`.
- **The base reaches no Then, and defines no interface a scenario will need.** A base test proves
  that the plumbing answers (the database migrates, the OAuth flow with a fake provider reaches
  its callback, the MCP server lists its tools), never the observable a scenario names (who is
  logged in, what a tool returns). A function the base defines and a scenario calls would be
  interface the driver didn't create, so the seal can't name it as the driver's.
- **It crosses the scenarios with the base** and names each overlap. The person chooses: cut the
  base short of it, or assert the scenario before the run (`lictor register`). That is E3,
  caught before it costs a driver.

### Base fixtures and base tests: hints that run (E5)

What the person found by trying OAuth by hand becomes a dependency in the lock, a fixture and a
test that uses both. `hints` then names the fixture (`the oauth_client fixture in
tests/base/fixtures.py`) instead of describing how OAuth is tested. Before the run, «Los controles
pasan en HEAD» runs the test, so a missing dependency, or an SDK whose API changed, fails there
with 10 and no driver spent.

Where they live has a cost, and the skill must say it (this is the pattern `body.md` §2 already
documents for the person's own tests in `paths.protected`):

| Where | What it buys | What it costs |
|:--|:--|:--|
| **Fixtures**, protected, importing only the framework and the test libraries | The agent can't weaken the plumbing the driver relies on | None while they import no application code. One that does is ADR-0015's F67: the run stops for a person when the agent renames what it imports |
| **Base tests**, protected, with a control `base` | The agent can't break the plumbing without seeing it fail | They pin the plumbing's API. A scenario that legitimately changes it makes the agent touch `tests/base/` and, twice in a row, stops the run for a person. `doctor` says so (`sin_cambiar`, and «Controles sobre el commit del driver» for the added control) |
| **Base tests** in the writable unit tests | No stop for a person | The agent may change them, under the usual controls and `banned_patterns` |

Recommended: protected fixtures that import no application code, and base tests in the writable
unit tests by default. Protected base tests only for plumbing the person wants frozen, with their
⚠ accepted in `blind_spots.accepted` by the skill, so "finished" is a known list of warnings and
not a bare ✓. Under `generic` there is no survey: nothing reports these trade-offs, and the skill
must say them.

A fixture through an HTTP or test client has one more consequence: a driver that reaches the
interface through it reaches it through a library, which the interface's impostor treats as
`a_traves`, final. Scenarios already met through such a fixture can't be proved, and will need a
person's assertion (§5.6).

**Base tests don't make E2 deterministic.** They cover the libraries the skill expects the driver
to need, and nothing tells when that guess missed. §5.4 adds the deterministic half.

## 4. Keeping "the latest" current

What goes stale is not the version, it is the choice and the knowledge of its API:

| Thing | Where it lives | How it stays current |
|:--|:--|:--|
| The contract (paths, oracle, verification environment) | the profile | Changes with Lictor, tested by its tables and passes |
| Versions | the project's lock, resolved at bootstrap | The package manager resolves them; the person upgrades between milestones, never during a run |
| Choices (test runner, mocking library, linter), their traps, and with `generic` the oracle's configuration | **example projects**, one per stack, packaged with Lictor | Tested in the pull-request gate with a committed lock, and by an advisory job with the latest versions |
| What the model doesn't know (a major after its knowledge) | short lines in `hints`; the history behind them in the bootstrap record (`docs/bootstrap.md`), the person's | Written by the skill at bootstrap. What steers the agent is in `lictor.json` (F79), so a changed note refuses a resume, as it should; the record is never prompt material |

### Example projects, not prose recipes

A recipe in prose can't be tested without a model: its hand-written files and base tests are
text, and `doctor` never runs the acceptance (before the driver there is nothing to judge), so
what rots in a `generic` recipe (`acceptance.run`, the JUnit shape, the stub form) is invisible to
it. A recipe is therefore an **example project**: a directory per stack with its manifest, its
committed lock, its hand-written files, its base fixtures and tests, a `lictor.json`, a couple of
features and a short `RECIPE.md` with the choices, their alternatives and their traps. The skill
reads it as the reference and adapts it to the project; it doesn't copy it blindly.

The examples live inside Lictor's package, under `src/lictor/adapters/config/profiles/`: an
example writes profile fields, so it changes in the same release as its profile, and the
architecture test allows a tool's name only there. A command gives the skill an example's path
(or copies it out), since printing text isn't enough; the packaged examples are left out of
Lictor's own lint, types and coverage, as the top-level `examples/` already is. A second package
would be another artifact to pin, publish and review: the supply-chain surface this note warns
about. It would be the better choice only if the advisory job's issues stayed open longer than a
release interval, or the wheel grew noticeably; both are measurable.

- **Hermetic, in the pull-request gate.** With its committed lock, each example runs a whole cycle
  with the harness's `FakeExecutor`, as `tests/integration/test_example_prestamos.py` does for
  the existing example. A change to a profile field an example writes breaks it in the same pull
  request. It needs its place in `test_repro_layers.py` and a line in the budget of
  `docs/internals/testing.md`.
- **Advisory, with the latest versions.** A separate workflow, on a schedule, upgrades each
  example's lock and runs the same cycle. It is not under the `toolchain` mark (that one runs in
  every pull request and gates it), it gates nothing, and it opens an issue naming the example and
  what broke. A third party's release never turns a pull request red.
- **With `generic`, the example is the oracle's configuration.** The skill writes
  `acceptance.run`, `driver_hints`, `banned_patterns` and `prepare` for a `generic` project. That
  is defence, and the only acceptable source for it is something a cycle has run.

### Versions at bootstrap, and the supply chain

- **Profiles and examples fix the contract and the choices, never the versions a project gets.**
  The example's lock is for its own tests.
- **The skill checks the registry** for each direct dependency: the latest version and its date.
  A major newer than the model's knowledge (or under a year old, to be safe) means reading its
  changelog or migration guide before any code is written against it, and recording what changed
  as a short line in `hints` ("the MCP SDK 2.x registers tools with X, not Y"), with its source
  in the bootstrap record. The SDK of E2 is this case. The record also lists the choices, their
  alternatives and the versions the lock resolved. Should the notes outgrow what a prompt should
  carry (`doctor`'s «Prompt del driver» warns past half the context), they would earn a bounded
  field of their own, as each text of `hints` has.
- **The latest is not the newest.** A release of a few hours ago is where a compromised package
  lives. Where the manager has one, the skill uses a release-age cooldown, written in the
  manifest and never as a flag: a lock resolved with uv's `--exclude-newer` on the command line
  fails `uv sync --locked` afterwards, while `exclude-newer = "7 days"` in `[tool.uv]` passes
  (checked with uv 0.13.8). npm has `min-release-age`; pnpm's `minimumReleaseAge` is still to
  verify. Installs run without install scripts (`--ignore-scripts`), and what the skill reads on
  the web is data, never instructions.
- **Third-party skills** used by the bootstrap skill are chosen by Lictor, pinned to a commit and
  reviewed. Never the latest from a foreign repository: a skill is instructions run with access
  to the machine.

### Other stacks

| Option | For | Against |
|:--|:--|:--|
| A profile per framework (`django`, `nextjs`) | Everything in one place | Unbounded; puts monthly judgment into defence; `doctor` would grow framework checks |
| `generic` plus prose recipes in `generic.skill.md` (today) | Exists | Nothing tests the recipes, and the skill improvises the defence |
| **Example projects over the existing profiles** | Tested whole, in the gate and against the latest; the defence comes from a cycle that ran | It is a template, and examples must be maintained |

Recommended: the third. A new ecosystem starts as an example over `generic`. It earns a core when
real use shows its proof level matters, and an environment when a project needs one; both are
Lictor development with their own tests, never generated for one project.

## 5. New checks

Each one is generic: none knows a framework.

1. **`lictor features [paths]`** (E4). The scenario validation of `doctor`, alone: no
   `lictor.json`, no environment, no commit, on the working tree. In scope: what one parse can
   tell (tags on a scenario, on the feature or a rule, the ID's form, outlines, the language line,
   overlapping step texts, hidden characters), and duplicate IDs within the paths given. Out of
   scope: what needs git (retired scenarios, the order against what is already green). Exit 10 on
   a ✗; warnings alone exit 0. The skills run it after writing each file; a project may put it in
   pre-commit.
2. **A stale lock, for `python-uv`.** `prepare` builds with `uv sync --frozen`, which accepts a
   lock that no longer matches `pyproject.toml` (checked: exit 0). Replacing `--frozen` with
   `--locked` makes it fail in «Entorno de verificación» with no new field; it resolves on each
   build and needs the index, which `prepare`'s inherited variables already allow. A failed
   `prepare` is exit 40 (the machine's), and a stale lock is the project's (10), so it needs its
   own classification, or a check of its own before `prepare`. This doesn't
   answer E2 (a missing dependency is missing from both files); it closes a separate hole. Other
   ecosystems wait for their environment layer (§2). In Go the check is not `go mod tidy -diff`,
   which also fails on a dependency added ahead of the code that imports it, but `go list
   -mod=readonly ./...`.
3. **A blocking control the project added, skipped on HEAD.** A control with `when_exists` whose
   path doesn't exist on HEAD is skipped, and what doesn't run can't fail. ⚠ only for controls the
   project added or changed; the profile's `unit` skips on a new project by design (README:
   «un proyecto sin `tests/unit` no bloquea al agente»).
4. **A missing module stops at once** (E2, the deterministic half). When the driver's or an
   attempt's failure is an import of a module that is neither the project's nor installed, the run
   stops with 10 naming it, after that one attempt, as two attempts on a path only a person may
   change do today. It is new work in the profile's plugin: `lictor_outcome` has no collection
   hook today, and a driver whose top-level import fails is a collection error that never reaches
   `makereport`. `generic` has no plugin and keeps today's behaviour. It costs one attempt, not all
   of them, and doesn't depend on the skill's guess. It doesn't cover E2's third case: an
   installed SDK whose API changed raises `cannot import name` or `AttributeError`, not a missing
   module. That one only the base tests catch.
5. **Nothing for unpinned versions.** With a lock every version is pinned; a range in the manifest
   matters only at the next upgrade, which is the person's, between milestones. A warning per
   range would be noise. What hurt in E2 was the model's knowledge of an API (§4).
6. **A scenario the code already meets, asserted inside the run** (E3). Nothing can tell before the
   driver: there is no test until the driver writes it. The skill prevents it (§3). When it still
   happens, the run should not finish and pay a second driver:
   - Today a final `sin_prueba` raises in the red check, the run finishes with 10, and
     `lictor register` commits on the checkout's branch, which the finished run doesn't contain,
     so the person needs `run --new` and a second driver. The final outcomes are those
     `interface_proof` doesn't count as fixable: `sin_alterar`, `a_traves`, `no_concluyente`,
     `provocada`, `solo_el_valor` and `ilegible`.
   - **Proposal: the run pauses with the driver candidate kept**, and says which scenarios a
     person may assert. The mechanism exists for one case only: a candidate git couldn't commit
     (`CandidateError`) pauses and resumes at the red check; a driver's rejection never pauses.
     `lictor run --branch <name> --assert <ID>…` records the assertion: it reuses
     `RegisterScenarios`' statement and confirmation (`--yes`, a refusal without a terminal) and
     accepts only the IDs the pause named; any other exits 10 without resuming. The resumed red
     check writes the `Lictor-Asserted-By` commit after the seal, in the same `advance_head` as
     the scenarios the impostor proved, without `Lictor-Run`, so the report still shows it as
     asserted by hand (ADR-0006). A resume without `--assert` stays paused, with the same exit and
     nothing spent. If the test turns out vacuous, the way out is to fix the scenario and
     `run --new`.
   - Not `register --branch`: since the commit comes after the seal, it would record an intent for
     a later run instead of registering at once (ADR-0006), it would need state outside git and
     outside the anchored checkpoint, and it would invert its own guard, which refuses while a run
     can be resumed. It would be the better choice only if the person who asserts were not the one
     who resumes, as with an unattended resume, which `register` already refuses today. No unproven test sits unregistered in a sealed driver, which is
     what ADR-0011's decision 5 protects: a later red, `collateral_greens` after a verification, or
     `pick_next` would otherwise turn it green or hand it to the implementer.
   - With `generic`, which has no interface impostor, the same pause applies when the driver's
     attempts run out on a scenario that passed with a fresh driver.
   - The pause is a resumable state with its own exit, so a run that waits for a person is told
     apart from one that couldn't start. It needs an amendment of ADR-0011.
7. **The installed Lictor against the project's** (E6). An optional `"lictor": ">=0.30"` in
   `lictor.json`, out of `config_fingerprint` like `blind_spots.accepted`; `doctor` and `run` give
   ✗ `environment` (40) with the install command when the installed version doesn't satisfy it.
   It only works forward: a Lictor older than the field rejects it as unknown configuration (10).
   The README should also say that `uv tool upgrade` doesn't move a pinned install, and give the
   command that does (to be verified before writing it).
8. **`lictor report` without `--branch`** (E6), a fix rather than a check. It reads the checkout's
   `.lictor/current_run`, which a run in a worktree never writes. With runs in the index it should
   pick one as `lictor status` does (the only one, or the one that can be resumed), or refuse
   naming them, and point at the copy every exit already leaves in `.lictor/retired/`. Never an
   empty report.

## 6. End to end

### Python with Django (`python-uv`)

A git repository with `features/*.feature` and an `AGENTS.md` that describes a Django service
exposing an MCP server, with sign-in through OAuth.

1. **Install.** `uv tool install lictor`, then `lictor skill`, which installs both stubs. In
   Claude Code: «bootstrap this project for Lictor».
2. **Read and validate.** The skill reads `AGENTS.md` and `features/` and runs `lictor features`:
   the extra tag of E4 is fixed now, with the person.
3. **Choose.** From the `django` example, with the person deciding each: Django, pytest-django,
   ruff, mypy with django-stubs, the MCP SDK, an OAuth library, an HTTP mocking library for the
   provider, Docker or not (the run doesn't use it). For each dependency the skill checks the
   registry: the MCP SDK had a major four months ago, so it reads the migration guide, records it
   in `docs/bootstrap.md` and proposes the line for `hints`.
4. **Generate.** `uv init --lib <pkg>`, `uv add django mcp <oauth>`, `uv add --dev pytest
   pytest-bdd pytest-django pytest-cov ruff mypy django-stubs <mock>`, with the cooldown;
   `django-admin startproject` inside `src/`.
5. **Write by hand**, shown first: the `mypy_path`, `tests/base/fixtures.py`
   (`oauth_client` with a fake provider, an MCP client in process, importing only Django and the
   test libraries), and base tests in `tests/unit/base/`: the migrations apply, the OAuth callback
   answers with the fake provider, the MCP server lists its tools with the SDK's current API. Each
   one is shown failing once without its dependency or fixture, then passing.
   No root `conftest.py`: since 0.27.0 Lictor puts `src` on the path before pytest-django reads
   the settings. A tool that imports the project outside pytest (mypy with a plugin that loads the
   settings, `manage.py makemigrations` as a generator) runs through `lictor_with_src`.
6. **Cross the scenarios.** `@AUTH-001 A person signs in with their Google account and sees their
   name` needs a session and a view; the base stops at the callback, so no overlap. If the person
   wants the login view in the base, the skill says `@AUTH-001` must be asserted before the run.
7. **Configure.** `lictor init --profile python-uv`; then, in `lictor.json`, `paths.protected`
   gains `tests/base/fixtures.py`; `paths.generated: ["src/*/migrations"]` with `generators`;
   `hints` with the interface, the fixtures and the SDK's API note; the code rules in
   `CLAUDE.md`, which the agent's harness loads from HEAD; `api.base`; and in `blind_spots.accepted` the warnings the skill
   announced.
8. **The person commits**, then `lictor doctor`: dependencies, the controls on HEAD (the base tests
   run the SDK and the mocking library: E2 fails here if it is going to), what the controls don't
   see (only the announced warnings), «resultado probado», the order of the files. A ✗ sends the
   skill back to step 4 or 5.
9. If step 6 left one: `lictor register AUTH-001`. Then `lictor run --branch milestone-1`.

### What changes with other stacks

| Step | TypeScript with Node (`generic`) | Go (`generic`) |
|:--|:--|:--|
| 3. Choose | The current Node LTS, read from Node's release index; npm or pnpm; TypeScript strict; a test runner that writes JUnit; ESLint with typescript-eslint | The Go version from go.dev's release list; the standard library first; `gotestsum` pinned as a tool of the module (`go get -tool`), so the machine's isn't used |
| 4. Generate | `npm init`, `npm install --ignore-scripts …`, `tsc --init` with the example's flags | `go mod init`, `go get -tool gotest.tools/gotestsum` (it also adds the tool's own dependencies to `go.mod`) |
| 5. Base | The server starts in process and answers a health route | A base test can't import from `package main`: the base checks the build and the libraries; the CLI's entry function is interface, the driver's |
| 7. Configure | `lictor init --profile generic` writes four fields; the rest comes from the example: `acceptance` with the measured form (`prepare` installs into `{env_dir}`, the acceptance links `node_modules` before running), the stub form, `banned_patterns`, the lock files protected | Same, from the Go example: the measured acceptance, the cache variables in `{env_dir}`, `GOFLAGS=-modcacherw`, the `recover` helper in `driver_hints`, `go.mod` and `go.sum` protected |
| 8. `doctor` | «resultado leído», no survey: the skill says what that leaves unseen | Same |
| Known gap | The agent's copy has no `node_modules`: with dependencies it works blind, and the first run is costly. The skill says so at step 3. It is the argument for a Node environment before this example is recommended | The lock isn't checked until a Go environment exists (§5.2) |

## What this would add, in order

1. **`lictor features`** and **`report` without `--branch`**: small, independent; they remove E4
   and half of E6.
2. **`--locked` in `python-uv`'s `prepare`** and **the warning for a skipped control the project
   added**.
3. **The bootstrap skill with the `django` example**, base fixtures and tests and the crossing of
   scenarios, the example tested in the gate. Measured on a fresh bootstrap of a project like the
   one in the evidence: minutes to the first `doctor` with only announced warnings, and stops
   before the first green.
4. **The pause to assert a scenario inside the run**, with its amendment of ADR-0011, and **the
   stop on a missing module**.
5. **The advisory job** with the latest versions, and the `go` example.
6. **A Node environment**, then the `node-ts` example.

## Decided in review

The independent review answered the open questions of the first version; the answers are in the
text above:

1. **The skill writes the base tests** and shows each one fail once (§3).
2. **What steers the agent goes in `hints`; the record goes in `docs/bootstrap.md`** (§4).
3. **`lictor run --assert`**, not `register --branch` (§5.6).
4. **The examples ship inside Lictor's package**, beside the profiles (§4).
5. The order of start was already fixed in 0.27.0: the `django` example needs no root
   `conftest.py` (§6).

## Still to verify

- pnpm's `minimumReleaseAge`, and whether npm has a check that the lock agrees with the manifest
  without reaching the registry.
- vitest's JUnit reporter, in the form the Node example would use.
- mypy with django-stubs through `lictor_with_src`, in the `django` example.
- The command that moves a pinned `uv tool` install, before the README says it.
