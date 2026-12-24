# Testing Lictor: the whole suite, the CI and its budget

`AGENTS.md` keeps what to run while editing and when closing a change. This file has the rest: every command, how the suite runs in parallel, the CI's layers and its budget, and testing without an LLM.

## Every command

### Testing & Verification (L2, L4 & L5)
```bash
# Fast unit tests (L2)
uv run pytest tests/unit -q

# Integration & architecture tests
uv run pytest tests/integration -n auto -q

# Same, without the slow audit reproduction cases
uv run pytest tests/integration -q -m "not repro"

# What the gates run (about 2 min on Linux), and what a PR runs of repro: one cell per mechanism
# class (docs/internals/repro.md); `-m "repro and exhaustive"` is what only the nightly runs
uv run pytest tests -n auto -q -m "not repro"
uv run pytest tests -n auto -q -m "repro and not toolchain and not exhaustive"

# The cases on Go and Node with the generic profile (go, gotestsum and node on the PATH; without
# them they skip, and with LICTOR_REQUIRE_TOOLCHAINS=1, as their CI job sets it, they fail)
uv run pytest tests -n auto -q -m "toolchain and not exhaustive"

# Coverage enforcement (L4 - minimum 90% branch coverage) of everything but repro, as the
# `coverage` control of lictor.json runs it; the nightly measures the whole number, repro included
uv run pytest tests -n auto -m "not repro and not exhaustive" --cov=lictor --cov-branch --cov-fail-under=90 -q

# Domain purity test coverage (L4 - minimum 95% domain coverage)
uv run coverage report --include="*/lictor/domain/*" --fail-under=95

# Security audits (L4). `uvx pip-audit` alone would audit its own environment, not uv.lock
# An advisory with no fix is accepted in the script's ACCEPTED, for the locked version and
# with its reason; when the lock moves off that version, the audit fails until it is deleted
uv run python scripts/audit_dependencies.py
gitleaks detect --no-banner

# Mutation testing (L5); the script also leaves the score where the `mutation` reader reads it.
# Whole, or one of the shards the CI runs (each is a control of lictor.json: `mutation-<n>`)
uv run python scripts/mutation_score.py mutants/score.json
uv run python scripts/mutation_score.py mutants/score.json --shard 1/2

# Every control of lictor.json and the acceptance (the repro cases), in a clean clone, in the real
# verification environment; without --keep-going it stops at the first blocking failure. Each test
# runs once: `coverage` runs everything but repro, and the acceptance only repro. Without --level it
# takes as long as the whole suite: it is for measuring, not for closing a change
uv run lictor check --keep-going [--control <id> ...]
```

### Running a Subset
```bash
uv run pytest tests/unit/test_routing.py::test_route_load_spec_seal_ok -q   # Single test
uv run pytest tests/unit/test_routing.py -k verify -q                       # By keyword
uv run lictor check --level L1,L2                                           # Gates from lictor.json
uv run lictor check --control types --control unit                          # Some controls by id
```

`lictor check` runs the controls in `lictor.json` plus the acceptance suite (`--control acceptance`), as a run would, and also the controls with `"stage": "check"`, which a run leaves to it: see «`lictor check` verifies what `run` would» below. Lictor's own mutation shards (`mutation-1` to `mutation-5`) and `audit` are `check`, so a run doesn't pay them in each attempt; `--level L1,L2,L4` still runs `audit`. The `coverage-domain` control reads the `.coverage` file left by the `coverage` control in the same clone, so it depends on that one running first in the same `check`.

## Several agents, the whole suite and the budget

- **Several agents on one machine:** `-n 4` instead of `-n auto`, or they slow each other down (F45).
- **The whole `tests` at once** (`uv run pytest tests -n auto`, as the nightly does) needs `--dist worksteal`: the `repro` cases are collected first, and with the default distribution each worker starts with a run of consecutive tests, so one worker got every `repro` case and ran them one after another while the rest sat idle (macOS went from 36 to over 90 min). A run of `-m "not repro"` or of only `repro` doesn't need it.
- **A finding's test goes to the lowest level that proves it; end to end only for a new mechanism.** The table of levels, and when an audit case may become a row, are in [repro.md](repro.md); a new repro case is a new mechanism class, and `test_repro_layers.py` counts them.
- **A new test slower than 10 s** needs the `repro` mark and a reason: something only seen with everything set up. The CI lists the others as warnings, and fails one outside `repro` from 30 s on Linux (`SLOW_TEST_LIMIT_S` in `ci_budget.py`), about 2.6 times the slowest such test there (11.6 s), and from 60 s on macOS (`SLOW_TEST_LIMITS_S`, by `RUNNER_OS`), which runs the same steps up to 4 times slower and where one already took 18.8 s.

Budget, measured in the CI. Going over is an issue, like a broken test. What a pull request runs is held by count, never by the clock, in every gate: each repro case has a mechanism class and each class one cell in a PR (`test_repro_layers.py`, see [repro.md](repro.md)). `scripts/ci_budget.py` holds the CI's figures and warns, never fails (but for a test outside `repro` past its OS's limit, and the nightly's trend, below); `timeout-minutes` is only the cut against a hung job, about 2.5 times what a job takes (a `lictor check` step's comes from its controls' `timeout_s`: see below the table). The gates take 2-3 min on Linux and 6.5-7.5 on macOS, more than the 1.8 times runners usually differ, so each OS has its own budget and its cut comes from the matrix (`cut`): `test_each_os_of_the_gates_has_a_cut_of_its_own_budget` holds them together.

| When | Budget |
|:-----|:-------|
| While editing | < 30 s |
| Closing a change, locally | < 3 min |
| Pull request, critical path, without the queue | < 12 min |
| Each job of the nightly | < 60 min |
| Self-verification (L1, L2, L4), one job | < 6 min |
| Mutation (L5), each shard's job | < 10 min |

The nightly's `Presupuesto` only warns too; its trend fails the night. A job of its own, «Tendencia del presupuesto» (`ci_budget.py trend`), reads the median of a job's last five good nights against its budget, looking for them in this night and the ten scheduled ones before it at most. Only a night the job succeeded counts: one GitHub cancelled for want of a macOS runner, or one that failed, neither breaks the trend nor adds to it, and if a rerun of it succeeds the night counts with the rerun's minutes (the trend reads each run's last attempt). A median over its budget fails the job with an annotation (`TREND_FAILS` in `ci_budget.py`). A job with fewer than five good nights has no trend, and that always warns and never fails («sin tendencia, 4 de 5 noches buenas en las últimas 11 programadas»), even when it succeeded in none of them. Only the jobs of the current run are judged, one cancelled without a runner included, so a job taken out of the matrix isn't judged by its old nights. A job's nights are those of its name: a macOS cell that runs a third of `repro` says so in its own («…, un tercio de repro»), so its trend never mixes with the nights that ran every case, and for its first four good nights it only warns that it has none yet. The summary has a row for each of them with a budget (its nights, minutes, median and budget), and reads «Tendencia: dentro» only when every job has its five nights and is within its budget. So one slow night breaks nothing, and a week over its budget leaves the nightly red until the suite is faster: the answer is never a looser budget. It runs only on the schedule: called by `release.yml` the event is the tag's push and the job skips, so the trend never stops a release, and an API that doesn't answer only warns.

The mutation is linear in mutants, and both their number and what each costs grow with the domain and its tests: 10 348 on 2026-11-26, 16 680 on 2026-12-08, when a pass of all of them reached its 900 s cut; on 2026-12-15 two shards took 464 and 475 s (about 50 ms per mutant), and a change of the 0.36.0 that slowed the tests (81-97 ms per mutant) took one to 807 s and cut the other at 900 s, so there were three; on 2026-12-16, with the 22 800 mutants of the 0.38.0, two of them took 399 and 403 s and the third, on a slower runner (the `lscpu` step tells which), 737 s (92 ms per mutant), so there were four, of about 5 700 mutants each; on 2026-12-17, in the CI of the 0.38.1, two of the four took 627 and 609 s, past the 600 s that adds one, so there are five. So it runs in shards (`scripts/mutation_score.py --shard K/N`), each a control of `lictor.json` (`mutation-K`) and a job of the CI's matrix («Mutación (parte K de N)», `--control mutation-K`). `shards` splits the modules of `[tool.mutmut]` whole, balanced by the nodes of their functions, where mutmut mutates; the split depends only on the sources, so every shard of one commit agrees on it, and a mutant of a module no shard names fails its shard. Each shard runs only its modules' mutants (`mutmut run <module>.x_* <module>.xǁ*`) and counts only them from `mutmut results --all true`, with the same `min_score` 95 over its own mutants: if every shard reaches it the whole pass does, so the threshold means what it did unsplit (it is stricter, never looser). Each shard must stay well under its 900 s `timeout_s`: add a shard (a control, a matrix value and `K/N` in each `run`) when one passes about 600 s, rather than raising the cut; `test_the_ci_runs_each_mutation_shard_once` holds the controls and the matrix together. `lictor check --level L5` runs every shard, one after another, in the same clone. Each `lictor check` step of the CI has its own cut, and each control's `timeout_s` (600 s by default, 900 s for each mutation shard) stays under it with what the rest of the step takes on a slow runner, so a hung control fails with its log and its verdict, and `--keep-going` goes on: `test_lictor_cuts_a_hung_control_before_the_ci_cuts_its_step` holds it.

## Testing Without an LLM

Set `backend.kind` to `"fake"` in `lictor.json` to use `FakeExecutor` (`adapters/agents/fake.py`). Its modes are `good`, `fail`, `cheat`, `conflict` (and its variants), `rate_limit`, `crash` and `idle` (ends its turn asking in prose, changing nothing: an idle attempt, 0.36.0), and they can be set per scenario. A refactor call has its own `refactor_mode` and writes only what `files_to_write` holds under `refactor` or `refactor:<ID>`: by default nothing, so it ends `unchanged`. `bootstrap_runtime` reads its options from `.lictor/fake_executor.json`, or accepts `executor=` directly. `tests/integration/test_e2e_demo_iva.py` runs full cycles against a copy of `examples/demo-iva/`, inside a linked worktree with `fake_executor.json` in its `.lictor/`: from the person's checkout the run would get a worktree of its own, without it.

For behaviour the modes can't express, pass `FakeExecutor(effect=fn)`: `fn(task, scenario_id, attempt)` runs arbitrary code in the agent's turn (forged bytecode, git commands, killing the run) and may return a status. `effect` can't go in `fake_executor.json`, so it needs `executor=`.

## Running in Parallel

The suite runs under `pytest-xdist` (`-n auto`), which is not in `addopts` because `mutmut` runs pytest without it. Each worker builds its own `template` under its own `tmp_path_factory` base, every case works in its `tmp_path`, and no test opens a port; `test_each_worker_builds_its_own_template` holds the first. The only thing workers share is the `uv` cache, which locks itself.

Every test has a `timeout` of 600 s (`pytest-timeout`, method `signal`, in `[tool.pytest.ini_options]`): the slowest case takes 84 s locally with coverage and CI runners are up to about 2.6 times slower, so 300 s left too little margin. A test that hangs fails with its traceback instead of stalling the suite. Keep the slowest case well below it. `mutmut` isn't affected: it kills its mutants by CPU time, far sooner. Memory is bounded by `scripts/mutation_score.py`: at most 4 mutants at once (`--max-children`) and 1 GiB of data per process (`RLIMIT_DATA`, which Linux enforces), so a mutant that loops piling up memory gets a `MemoryError` and counts as killed. One that turned `os.scandir(entry.path)` into `os.scandir(None)` in `hash_tree` reached 13,8 GB without it, and hung the self-verification in CI.

No test judges a wait by the wall clock: a loaded machine made `< 4 s` fail twice (F22, F39). A test of a call that must not wait for a process leaves that process alive for `DETACHED_LIFE_S` (300 s, `Detached` and the `detached` fixture in `tests/conftest.py`) and checks it is still alive when the call returns; one of a timeout gives the command that long and checks the mark it would leave at its end isn't there. Either fails only if the call really waited, and the fixture kills what is left.

The CI runs in layers (`.github/workflows/`). Its first job, `Cambios` (`scripts/ci_changes.py`), reads what the change touches: one that touches only `site/`, which `web.yml` builds and tests, skips every job of the suite, and `CI passed` accepts their `skipped` only then; `Dependencias y secretos` runs always. It compares a pull request's merge commit with its base, and a push with its `before`, counting a rename's source and destination, and fails towards the suite: no diff, an empty one, or any path outside `site/` runs it whole. `CI passed` must always report, because the ruleset of `master` requires it: a filter by paths on the whole workflow would block every pull request of the website.

`Cambios` also names the layer the event runs (`layer`, `ci_changes.py`), and each job's `if` reads it:

| Event | Layer | What runs |
|:------|:------|:----------|
| Draft pull request (`opened`, `synchronize`, `reopened` while a draft) | `draft` | `Cambios`, the gates on Linux with Python 3.12 (lint, format, types, architecture, every test but `repro`: about 3 min), `Dependencias y secretos`; `CI passed` checks them and then fails («Borrador: solo la capa rápida…») |
| Pull request ready for review (the same events, and `ready_for_review` when a draft becomes one) | `pr` | Every Linux job: the gates with 3.12, 3.13 and 3.14, `repro` in two parts (one case per mechanism class), «Cadenas: Go y Node», the self-verification, the mutation shards, `Dependencias y secretos` |
| Push to `master` | `master` | Only what the pull request didn't run: the gates and `repro` (two parts) on macOS with 3.14 |
| Every night, by hand, and a tag `v*` (`release.yml`) | `suite-completa.yml` | Everything on the six platforms (on the scheduled night, a third of `repro` in each macOS cell: see below), `exhaustive` and the toolchains included, and `Dependencias y secretos`, which `master` doesn't repeat: an advisory published after the last pull request shows the next morning, and a release doesn't publish over it |

**The nightly's macOS runs `repro` in thirds.** A macOS cell took 59 of its 60 min (2026-12-24), about 47 of them in `repro`. On the scheduled night each of the three runs everything but `repro` whole, and then one third of `repro` (`--splits 3 --group <n>`, from `.test_durations`), even if the first part failed: about 29 min, estimated. The job `turn` (`scripts/ci_repro_turn.py`) gives each Python its third by the day in UTC, once per run, so the three cells take three different thirds; they rotate each day, and in three days in a row each Python has run them all, while the cases and their durations don't change. If `turn` fails, `--group` is empty and the macOS cells fail: they never run less in silence. What shows later is a failure of a `repro` case only on macOS and only with one Python: up to two nights. A release doesn't take that risk: by hand (`workflow_dispatch`) and called by `release.yml`, macOS runs every case in the three Pythons, near its 60 min; `gh workflow run suite-completa.yml --ref <branch> -f split_macos=true` runs the night's form by hand. Every macOS cell leaves its tests' durations as JUnit XML in the artifact `durations-macos-<python>`, for 14 days. `test_repro_layers.py` holds that the three thirds are every case once, and `test_scripts.py` the rotation and who splits.

macOS left the pull request because it set its critical path (a `repro` part took 18-20 min where Linux finishes in 10-15) and its queue (a median of 9.7 min, up to 48.5, on 2026-12-15); a failure only macOS sees shows on `master` minutes after the merge, and the nightly and every release still run it. `master` doesn't repeat the Linux jobs because the ruleset requires a branch up to date with `master` before its merge: the pull request already ran them on the tree `master` gets. A draft runs only the fast layer, and the whole pull request runs once, when it is marked ready; a draft's `CI passed` checks the fast layer's jobs as any layer's and then fails, so a success of the fast layer never stands for a SHA the ruleset could merge before the full layer finishes (it runs and fails, never skips: GitHub counts a skipped required check as passed); the `concurrency` group cancels a draft's run still going. An event nobody foresaw runs the `pr` layer, never less. `CI passed` holds each layer to its list: the jobs the layer runs must succeed, and every other one must be `skipped`, so a job that ran where its layer leaves it out fails it too, and on `master` a failed macOS job fails it as it fails the run. A change that touches only `site/` leaves only `Cambios` and `Dependencias y secretos` (the latter not on `master`). `test_the_heavy_jobs_of_the_ci_depend_on_the_changes_and_ci_passed_on_all` holds `CI passed`'s lists with each job's `if`, and `test_macos_runs_the_same_steps_as_linux` holds that the macOS jobs run the Linux jobs' steps (a YAML anchor) with their own runner and Python. The `toolchain` cases (Go and Node with `generic`, `test_v0_23_0_toolchains.py` and `test_v0_23_2_toolchains.py`, the latter with a module proxy on disk (`go_proxy`) so Go's module cache fills without a network, their own harness `repro/toolchains.py` with an oracle that runs `go run` or `node` on each green's tree) run only in their job, «Cadenas: Go y Node», on Linux with Go 1.26, `gotestsum` v1.13.0 and lizard 1.25.0 (`uv tool install`, for `generic`'s complexity recipe), once with Node 24 (the maintenance LTS) and once with 26 (the active one), since a recipe of the skill broke on 24 alone; each from the first release whose JUnit reporter names a case by its `describe` (`^24.21.0`, `^26.8.0`, nodejs/node#60220), not whatever version of the line the image caches. `test_person_marks_reporters.py` is `toolchain` without `repro`, so the gates and the self-verification collect it too: its Go cases skip there without `gotestsum`, and its Node cases run on the image's default Node (22 on ubuntu-24.04) and expect the class name `test` that Node gives before those releases. The job sets `LICTOR_REQUIRE_TOOLCHAINS=1`, so a missing tool fails instead of skipping; every other job leaves them out by their mark, and locally they skip without the tools. In a pull request, `-m "not repro"` runs on Linux with Python 3.12, 3.13 and 3.14, and on `master` on macOS with 3.14 (3.12 on macOS is what a maintainer runs locally). `repro` runs on Linux with 3.13 in a pull request and on macOS with 3.14 on `master`, each in two parts split by `pytest-split` from `.test_durations`, and only one case per mechanism class (see [repro.md](repro.md)): 145 cases and 35 min in series on the runner, where the 403 of every class's cases took 91 min in four parts (2026-12-15). Two parts take about 4.4 min of tests each on Linux and should take 11-13 on macOS; the cut stays at 25 min. `CI passed` reads each matrix's single result (`needs.repro.result`), so the number of parts doesn't change it. The self-verification measures coverage without `repro`, and the mutation runs in a job of its own beside it (`Mutación`). A last job (`Presupuesto`, `scripts/ci_budget.py`) compares each job and, in a pull request, the critical path with the budget, the queue apart, and warns without failing; on `master` (`ci_budget.py apart-jobs`) the macOS jobs run apart, nobody waits on them, and each is compared with its own budget alone. It skips with the suite, and leaves skipped jobs out. `suite-completa.yml` runs everything, `exhaustive` included, on the six platforms (but for the thirds of the scheduled night's macOS, above): every night (off the hour, which GitHub delays least), by hand, and before a release, which `release.yml` only publishes if it passes. It runs with `--dist worksteal` (see «What to run and when»), and its own `Presupuesto` (`ci_budget.py apart-jobs`) compares each job with its 60 min, without the critical path of a pull request, and never stops the release that waits on it. Its Linux 3.12 cell measures the whole coverage, `repro` included, in its summary; its Linux 3.13 cell leaves the artifact `test_durations`, the duration of every `repro` case without coverage. Copy it over `.test_durations` when the repro cases change much; a case missing there counts as the average, so a new one is never lost, only worse placed. `exhaustive` marks every repro case beyond the one cell of its mechanism class (the repro `conftest.py` sets it from `@pytest.mark.mechanism`), which a PR doesn't run; `lictor.json`'s acceptance leaves them out too. A nightly can fail without a failed test when GitHub finds no macOS runner («not acquired by runner»): rerun it with `gh run rerun --failed <id>`, which before a release also reruns the publishing job that waited on it.

`tests/conftest.py` gives every test its own `TMPDIR` and a `LICTOR_HOME` beside it, so no test writes the real `~/.lictor`: Lictor refuses a home under the temporary directory, and every directory pytest hands out is under the system's. It also clears the variables of a verification that may be running the suite, test by test: left in place, a nested `uv sync` would rewrite the verification environment and a nested pytest would load its plugins. It can't happen at startup, because xdist workers inherit them. A test that launches an interpreter with an exact environment needs `-B`, or its bytecode lands in that environment and fails the hash.

