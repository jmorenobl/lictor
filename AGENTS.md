# AGENTS.md

Guidance and operational constraints for AI agents working on **Lictor**.

## Project Overview

Lictor is a deterministic harness and agentic runtime that implements Gherkin acceptance scenarios using an autonomous coding agent, systematically verifying each implementation through strict multi-level quality gates (L1–L5).

- **Language / Runtime:** Python >= 3.12 (managed via Astral `uv`)
- **Core Architecture:** Hexagonal Architecture (Ports and Adapters) enforced with `import-linter`
- **Primary Dependencies:** LangGraph, Pydantic v2, Typer, `gherkin-official`, `defusedxml`

> **Known limitations:** a green commit doesn't yet withstand an adversarial agent: see «Known limitations» in [docs/internals/isolation.md](docs/internals/isolation.md).

---

## Essential Commands

All commands are executed using `uv`. Always run them from the repository root.

```bash
uv sync --all-groups                      # Install all dependencies including dev tools
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict src scripts
uv run python scripts/check_architecture.py
uv run pytest tests/unit -q
```

### What to run and when

The CI gives the green. Locally, run what fails fast, once; never the whole of `repro` or `lictor check` without `--level` before a pull request (that took over 45 min, and the CI repeats it).

- **While editing:** the test file you are working on (`uv run pytest tests/unit/test_x.py -q`), `uv run ruff check <files>`, and `uv run mypy --strict src scripts` if a type changed.
- **Closing a change, once** (about 2.5 min):
  ```bash
  uv run lictor check --level L1,L2,L4     # lint, format, types, unit, architecture, coverage without repro, audit, secrets
  uv run pytest tests -n auto -q -m smoke  # the 10 cases with the whole configuration of `lictor init`
  ```
- **Repro:** only the exact case (`uv run pytest <node id>`), to reproduce a failure of the CI. The files sit in a directory per mechanism family (`tests/integration/repro/<family>/`), each file whole where most of its cases belong: a directory is neither every case of an area nor cheap to run, so there is still no «repro of the area».

Every other command (integration, `repro`, toolchains, coverage, mutation, audits, a whole `lictor check`), the CI's layers, its budget, running in parallel and testing without an LLM (`FakeExecutor`) are in [docs/internals/testing.md](docs/internals/testing.md). The audit reproduction cases have their own rules in [docs/internals/repro.md](docs/internals/repro.md): read it before touching `tests/integration/repro/`.

---

## Architectural Boundaries (.importlinter)

Lictor strictly enforces hexagonal architecture layers. Dependencies only point inward:

```
[CLI / Bootstrap]
       ↓
[Orchestration (LangGraph)]
       ↓
[Application (Use Cases & Ports)]
       ↓
[Domain (Pure Models, Rules & Routing)]
```

### Layer Contracts & Rules:
1. **Domain Purity (`lictor.domain`):**
   - Zero framework or adapter dependencies.
   - **Forbidden imports:** `lictor.adapters`, `langgraph`, `typer`, `pydantic`, `defusedxml`, `gherkin`.
   - Contains pure Python dataclasses, business rules, routing algorithms, and domain error definitions.
2. **Application Layer (`lictor.application`):**
   - Coordinates domain models and defines ports (`lictor.application.ports.py`) via `typing.Protocol`.
   - **Forbidden imports:** `lictor.adapters`, `langgraph`, `typer`, `pydantic`.
3. **Orchestration Layer (`lictor.orchestration`):**
   - Composes LangGraph state graphs and workflow nodes.
   - Receives adapters already instantiated via dependency injection from `lictor.bootstrap`.
   - **Forbidden imports:** `lictor.adapters`.
4. **Adapter Independence (`lictor.adapters.*`):**
   - Adapters (`agents`, `vcs`, `runner`, `readers`, `spec`, `store`, `config`) implement application ports.
   - Adapters must never import from each other.

---

## How a Run Works

`lictor run` drives a 20-node LangGraph graph (`orchestration/graph.py`), and each scenario moves through `pick_next → implement → verify → commit | quarantine`, and after `commit` through `refactor → verify_refactor → commit_refactor` (ADR-0010). When nothing is left to implement, the run consolidates its design through `consolidate → verify_consolidation → commit_consolidation`, then runs once the controls the person moved to the run's end (`verify_run`, ADR-0007), and what the driver was sealed without goes through `assert_scenarios → pause → commit_assertions`, where a person asserts what Lictor can't prove (ADR-0025). The pieces that interact:

- **Routing is split.** Most conditional edges are pure functions in `domain/routing.py`, tested without a graph. A few trivial ones are closures in `create_graph`. Graph state is a flat serializable `TypedDict`; nodes convert to and from domain types at the boundary (ADR-0003).

The detail of each mechanism lives in `docs/internals/`, one file per area. Read the file of the area you are changing before editing it: each point there names the functions, ADRs and findings involved, and the invariants that tests hold. Search them with `grep -rn '<name>' docs/internals` when you only have an identifier.

- [The oracle: driver, red check and proofs](docs/internals/oracle.md): Git is the source of truth for green scenarios, and for what they were green for · The red is judged by class · A fresh driver is judged test by test · The driver's retry repairs its attempt · A driver HEAD already holds is judged before any agent writes one · What wasn't proved travels with the seal · The profile declares what makes the oracle valid · A new scenario the code already meets is proved, not assumed · The stubs' impostors ask for an assertion of a Then · A step that names an entry point enters through it · What a Given fixes is weighed by what reaches the code · Without a plugin the driver declares its stubs' constants · The seal counts the Thens no constant moved from the red · The driver's commit passes the controls that block every attempt · The seal names the interface the driver created · Collateral greens skip the agent, even a quarantined one · Each collateral names the commit that turned it green · Scenarios map to tests by what they executed, or by name · A person asserts at the end of the run what Lictor can't prove · A person registers what Lictor can't prove, with a test · A project may allow an assertion without a terminal, from a commit · A green that leaves `features/` is retired, and its driver says so · A person's test waits for the scenario that brings its piece · A red run whose service wasn't there told nothing · The impostors' runs may run side by side, and give what serial gives.
- [The refactor after each green](docs/internals/refactor.md): A refactor follows each implemented green that has something to ask · The refactor sees complexity, and may not raise it · The refactor sees duplication, and may not add to it · The refactor stays in what its scenario changed · The threshold is the refactor's goal, and the run says what stayed open · The run consolidates its design, and says what stayed open.
- [Controls, reports and verdicts](docs/internals/controls.md): L0 gates are not controls · `lictor check` verifies what `run` would, and what it leaves for later · A suite that crashed proves nothing · Readers read facts; the domain gives every verdict · A result is a variant, and the journal keeps a projection of it · The agent's commands come from the controls · A failure the profile can fix is fixed once, and verified whole · The agent's loop checks its scenario; every check runs once before it ends · The public API is compared with the commit the run started from, or where it left `api.base` · An implementation says what it rewrote that was there before the run · A run says what its greens can be trusted for · The check of each control that blocks every attempt is granted to the agent as is · A minimum of coverage with nothing measured waits for the first green · The report sets each role's turns against their limit · A control of the run's end runs once, and blames no scenario · `lictor check` runs the whole suite, all together · `lictor check` tells what waits with work open, and runs everything with it closed · A suite has a budget, and a run never fails by time · The agent hears what the whole acceptance costs, and the person may take it from the implementer · A command's duration doesn't count its services' start. · Each command of a verification starts from the commit · The report says where each scenario goes in, and what its green leaves unproved.
- [Preconditions and the start contract](docs/internals/start-contract.md): Prerequisites are checked before anything is spent · `doctor` and a new run check the start contract · `doctor` and a new run measure the driver's prompt before any call · `doctor` tells what the last run's calls started with · `doctor` warns of what would cost driver attempts · `doctor` tells the order of the pending files, and the tests only the CI runs · The controls that block pass on HEAD before the first attempt · A run tells what it changed that no control executed · The start contract reads the CI, and `--cov` as pytest-cov does · `doctor` and a new run tell the suite's budget and the pyramid on HEAD · `doctor` and a new run check the services before anything is spent · A command the profile can't read is declared, never accepted · Each entry point was seen entering on HEAD, and it is remembered by commit · The test base fails without each service.
- [Isolation, integrity and resume](docs/internals/isolation.md): A run works in a worktree and a branch of its own · The agent works in a copy, and the project belongs to the user · The harness's paths only a person changes · `lictor.json` only a person changes, in every profile · The person's local harness reaches each copy, never a commit · Temporary directories are private · What was observed of a commit belongs to the checkout · One run per worktree at a time · What's verified is what's committed · An implement attempt starts from HEAD, or from the attempt a gate rejected before running it · The driver's retry starts from its attempt · The seal changes who may write what · Untrusted commands are wrapped in `IntegritySnapshot` · Git runs hardened · The control files include the common directory · A resume compares against the anchor · A resume tells what it won't see · One decision says whether a run can go on, and every command asks it · `run --new --branch <nombre>` replaces the run of the index with that name · Checkpoints are written synchronously · `.git/config` is guarded by its keys · A run's evidence reaches the checkout at every exit · A service lives in its guard's group, and nothing of it outlives Lictor.
- [The verification environment and the profile](docs/internals/verification-env.md): Verification runs in its own environment · Project code never enters the interpreter's startup · A uv workspace gives a code root per member · Verification starts from an empty environment · Each command has an empty home of its own · `prepare` doesn't share its environment with the commands · The profile owns what verification guarantees, in three classes · `lictor.json` holds what the person decides · `hints` has a cap, and `scoped_hints` gives it a scope · `forbidden_paths` and `banned_patterns` are heuristics of the profile · Generated files are added, never rewritten, and aren't measured · The acceptance is marked, and pytest-timeout doesn't cut it · `lictor_with_src` runs a tool that imports the project outside pytest · `LICTOR_DUE` tells every control what is due · A service starts in each clone that needs it, and its ports are Lictor's · A service Lictor doesn't start is only probed · A withdrawn service isn't there for one command · Each run of the impostors side by side has a `TMPDIR` of its own · `entry_points` and `base` are the project's.
- [The agent, pauses, exits and evidence](docs/internals/agent-and-lifecycle.md): A quarantine may blame the driver, without claiming it · A quarantine says when the Then never moved from the red · A quarantine is not final within the run · An attempt that changes nothing stops its scenario with its reason · A declared conflict is judged by its attempt, not by its text · A path only a person may change stops the run, not the scenario · A seal with a conflict on scenarios waits for a person · A run pauses at its end for a person's assertion · An implementer that blames the sealed driver goes to a quarantine of its own · A test left to assert is guarded as a green · Pausing is an interrupt · A budget pauses a run between scenarios, and before the driver · A run with nothing pending calls no agent · A backend that answers badly doesn't cost a scenario · The prompt goes by the backend's input, never in an argument · A backend whose process couldn't start pauses at once, and says why · Exit 40 means "couldn't run", not "the work failed" · Each role has its own model and effort · The agent runs with the person's harness · A hook that rewrites a granted command pauses the run · An agent deletes files with Lictor's command, confined to its copy · The project keeps a stub of the skill; the content is the installed version's · Every wait for a process is bounded · The prompt gets the scenario as its author wrote it · The project's instructions are its harness's, and each prompt says where they stand · Each agent hears the hints of the scenarios it works on · Status comes from structured fields, never from the text · An agent says what it decided where the specification is silent · The terminal tells each step, from the journal · Every exit explains itself · A run's evidence lives in `.lictor/runs/<run_id>/<owner>/` · What goes to the prompt is bounded; the rest goes to `runs/` · The prompts count the greens; the driver names those it reads whole · The implementer and the driver hear the person's tests that wait · The terminal and the report tell what the services did · The prompts tell the project's entry points.
- [The skill `lictor-bootstrap`](docs/internals/skills.md): The text · Its sizes · Its examples load.

---

## Constraints Enforced by Tests

These are easy to trip:

- **No profile tool names in `src/lictor` outside `adapters/config/profiles/`.** `test_no_profile_tool_names_outside_profiles_dir` fails on any standalone `ruff`, `mypy`, `pytest`, `pytest-bdd` or `uv` in source, including docstrings, comments and prompt templates. Toolchain specifics belong in profiles.
- **The profile's modules are written for Python 3.9.** They run in the project's interpreter. `test_profile_modules_python39.py` parses each `python_uv/lictor_*.py` with 3.9's grammar, requires `from __future__ import annotations` where annotations would be evaluated, and refuses `isinstance(x, A | B)`; where `uv python find 3.9` finds one without downloading, it also imports each module there. Before 0.17.0 three of them failed to import on 3.9.
- **The domain can't import I/O modules** (`subprocess`, `sqlite3`, `shutil`, `os`, `socket`). `test_domain_has_no_io_imports` checks this separately from `.importlinter`.
- **`schema/lictor.schema.json` must equal `LictorFile.model_json_schema()`**, the file a person writes, not the resolved `LictorConfig`. After changing `adapters/config/models.py`, regenerate it with `export_config_schema` (`adapters/config/loader.py`).
- **Every repro case has one mechanism class, and each class one cell in a PR.** `test_repro_layers.py` fails, by count, on a case without `@pytest.mark.mechanism`, a class without its line in `tests/integration/repro/mechanisms.py`, or a class with other than one `pr=True` cell; the rest run at night. A finding's test goes to the lowest level that proves it; a new repro case is for a new mechanism, with a class of its own ([docs/internals/repro.md](docs/internals/repro.md)).
- **Mutation testing covers the domain and the small application modules** listed in `[tool.mutmut]` (`anchor`, `events`, `seal`, `spec_history`, `agent_events`, `commit_green`, `commit_refactor`, `commit_consolidation`, `quarantine`), with the test files listed there. Tests for new domain modules must be added to that list to count. The four large use cases stay out: their decisions live in the domain (`classify_agent`, `keeps_attempt`, `path_within`, the routing), and manual mutants cover their wiring against the whole suite.


---

## Project Structure

The tree of `src/lictor/` and `tests/`, with what each package holds, is in [docs/internals/structure.md](docs/internals/structure.md).

---

## Code Style & Conventions

- **Python Version:** 3.12 idioms throughout (`X | Y` union types, built-in collections `list[T]`, `dict[K, V]`).
- **Typing:** Strict typing mandatory (`py.typed` is packaged). Every function, method parameter, and return value must have explicit type annotations.
- **Line Length:** 100 characters maximum (configured in Ruff).
- **Suppressions:** Avoid `# noqa`, `# type: ignore`, or `# pragma: no cover`. If an external library has missing stubs, use targeted overrides in `pyproject.toml` rather than inline ignores.
- **Domain Errors:** Raise domain-specific exceptions from `lictor.domain.errors` rather than generic `ValueError` or `RuntimeError`.
- **Event-Driven Auditability:** Significant domain actions must emit typed `Event` objects adhering to CloudEvents specification.
- **Language:** The process is in English: commits (Conventional Commits), pull requests, reviews, contributor docs and new ADRs. User-facing strings, error messages and event data are still in Spanish; identifiers and docstrings are in English. Scenarios keep the language their author wrote them in. Older commits, ADRs and design documents (`references/`, `docs/adr/`) stay in Spanish. The process around a change is in [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Agent Dos and Don'ts

### Do
- Run `uv run ruff check .`, `uv run mypy --strict src scripts`, and `uv run python scripts/check_architecture.py` before completing any change.
- Implement new capabilities starting from the Domain and Ports, then implement Use Cases, and finally attach Adapters.
- Provide comprehensive unit tests in `tests/unit/` for all new domain and application logic.
- Mock or fake external processes (`subprocess`, `git`, external CLI binaries) using corresponding ports in unit tests.
- Describe a new or changed mechanism in its file of `docs/internals/`, not here: this file keeps the commands, the boundaries, the constraints and one line per mechanism in the index of «How a Run Works», and Claude Code warns past 150k characters.

### Don't
- **Never** import `pydantic` or any third-party framework into `src/lictor/domain/`.
- **Never** create cross-dependencies between adapter packages (e.g., `adapters.agents` importing `adapters.vcs`).
- **Never** perform direct git operations (commit, push, checkout) inside agent tasks unless specifically implementing the `Vcs` port.
- **Never** lower coverage thresholds in `pyproject.toml` or `lictor.json` to make tests pass.
