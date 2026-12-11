# ADR-0027: A project's code roots are resolved, and `python-uv` verifies a uv workspace

## Status
Accepted (2026-12-11), for 0.35.0, after Fable review. It comes from the idea
[Projects with several packages](../ideas/uv-workspaces.md), whose four questions the maintainer
answered the same day, and from Encina Cloud, which can't start with Lictor without it. Points 2
and 8 refine the answers to questions 2 and 3; the reasons are there.

## Context
A repository may hold two Python distributions with different dependencies: Encina Cloud has a
Django portal and a CLI that is published on its own and must not pull in Django, and its
acceptance tests import both. The shape that fits is a
[uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/): a root `pyproject.toml`
with `[tool.uv.workspace]`, one `pyproject.toml` per member, `portal/src/encina_portal` and
`cli/src/encina_cli`, and a single `uv.lock`.

`python-uv@0.3` assumes one code root, `src/`, and one distribution, the root's:

| Where | What it assumes |
|:--|:--|
| `paths.writable`, `code_paths`, `hints` | `src/` |
| `acceptance.driver_hints` | the driver creates the interface «en src/», and «src/ ya está en el path» |
| the commands of `types`, `complexity`, `duplication`, `api` and `survey`, the `agent_run` of `complexity` and `duplication`, and `coverage`'s `adds` | `src` as an argument, `--cov=src` |
| `verification.prepare` | `--no-install-project`: with a virtual root it still installs every member, editable; with a root that is a project, no member's dependencies |
| `lictor_project_path`, `lictor_with_src` | append `<root>/src`; the metadata finder answers and locates files under it |
| `lictor_metadata` | reads the root's `pyproject.toml` only, and finds a module under `src/` or the root |
| `lictor_coverage` (the agent's coverage) | `--cov=src` when the arguments name none |
| `lictor_survey` | takes one code root, and stops at any folder with a `pyproject.toml`: «Son otros proyectos, y no se miran» |
| the survey's report and the domain | one `code.dir` (`SurveyReport.code_dir`, `Unexecuted.code_dir`, `blind_spots`) and one `metadata` |
| `python-uv.skill.md` | `src/` throughout |

What uv does, measured with uv 0.13.8 on scratch workspaces:

- **`uv sync` installs the dependencies of the members it syncs.** With a virtual root (no
  `[project]`) it syncs every member. With a root that is a project, only the root and what it
  depends on, unless `--all-packages`. On a project without a workspace,
  `uv sync --frozen --all-packages --no-install-workspace` installs exactly what
  `--no-install-project` does.
- **`uv run` in the agent's copy imports what `uv sync` installed.** With a root that is a project
  and doesn't depend on its members, `uv run python` can't import them.
- **Members.** `members` and `exclude` are globs matched per path component; `*` matches a
  dot-directory; there is no brace expansion; `./cli` and `cli/` are normalised. A matched
  directory without `pyproject.toml` is skipped only if it holds no file; otherwise uv refuses the
  workspace. A member with its own `[tool.uv.workspace]` is refused (nested workspaces). A pattern
  may reach outside the root (`../x`).

Two facts of Lictor shape the decision as well:

- **`hints` lives in `lictor.json`.** `init` writes the profile's, rendered with `hint_values`,
  and a later change to the profile doesn't reach it.
- **The profile's strings are resolved in two places.** `load_config` merges the profile and
  `lictor.json` with the project at hand; `resolve_defences` takes the profile-only fields
  (`code_paths`, `driver_hints`, `survey`, `verification`) without the project.

The workaround, one root project with both packages under `src/` and a second packaging manifest
for the CLI, works with 0.3, but writes the CLI's dependencies twice and makes the project choose
its shape to suit its harness.

## Decision
1. **Code roots (`sources`) replace every literal `src`, and the profile says how they are
   resolved.** `sources` is a field of the profile only (ADR-0020, point 4), and data, as
   `hint_values` is, so no tool's name reaches the code outside the profiles:

   ```json
   "sources": {"root": "src",
               "workspace": {"file": "pyproject.toml", "table": "tool.uv.workspace",
                             "project": "project"}}
   ```

   The adapter reads the file without running anything and lists the directories the patterns can
   reach, each with whether it has the file, a `src/` and a workspace table of its own. A pure
   function of the domain decides (`resolve_sources`):
    - without the table: one root, `src`, whether or not it exists, as in 0.3;
    - with it: each member that `members` matches and `exclude` doesn't, with uv's glob semantics
      above, sorted by path, and the root first if it has `[project]`. A member's root is
      `<member>/src` if that directory exists in the tree being loaded; a member without it, and
      a project root without `src/`, give no root: a command over a root that doesn't exist fails
      (`mypy` exits 2 on it, and `types` blocks). The resolution keeps each root's owner, its
      member's directory, and the members without a root. A member starts with its package's
      first file committed (`cli/src/encina_cli/__init__.py`); point 8 says so.
    - The configuration fails to load (exit 10), with a message that names what and why: a
      matched directory with files and no `pyproject.toml`, or with a workspace of its own, as uv
      refuses them; `**`; a pattern or member outside the project; a
      root with a character outside `[A-Za-z0-9._/-]` (roots are written unquoted in commands
      and joined by `:`); a `members` that isn't a list of strings, or a file that isn't valid
      TOML.

   `load_config` resolves the roots once and keeps them in `LictorConfig.sources`, which isn't
   in `LictorFile`: the schema doesn't change, and `lictor.json` can't write it (answered
   question 1). `resolve_defences` receives them.
2. **`{source}` repeats a word once per root**, in the fields of this table and nowhere else:

   | Mode | Fields | `{source}` with roots `portal/src`, `cli/src` |
   |:--|:--|:--|
   | command | a control's `run`, `adds`, `agent_run` and `agent_fix`, `acceptance.run`, `survey.run` | each whitespace-separated word that holds it, written once per root and separated by a space: `mypy {source}` → `mypy portal/src cli/src`; `--cov={source}` → `--cov=portal/src --cov=cli/src` |
   | paths | `paths.writable`, `paths.protected`, `paths.generated`, `code_paths` | each entry that holds it, once per root: `{source}/*/migrations` → `portal/src/*/migrations`, `cli/src/*/migrations` |
   | text | `hints`, `scoped_hints[].text`, `acceptance.driver_hints` | each word that holds it, once per root, joined by `, `; the run of `.`, `,`, `;` and `:` that ends the word is kept once, after the last copy: «en {source}/<paquete>/.» → «en portal/src/<paquete>/, cli/src/<paquete>/.» |

   It is expanded at load, on the merged data and before `LictorConfig.model_validate`, so the
   validators of `paths` (`_validate_no_writable_overlap`, `generated_problem`, the carve-outs)
   see roots; in `resolve_defences` for the profile's fields. The cap of `hints` and of each scoped text is checked
   on the expanded text, and its message names the roots. `{source}` in any other field, or with a
   profile that declares no `sources` (`generic`), exits 10, as `{out}` in `agent_select` does.
   `agent_tools` is outside the table: a grant is a prefix, and the profile's need no root.
   A word is split on whitespace, not by the shell: inside quotes it still repeats
   (`sh -c 'mypy {source}'` works), and a word ending in shell punctuation repeats it
   (`for d in {source}; do` gives `portal/src; cli/src; do`): write the list as its own word. In
   a text, a closing bracket repeats too: `({source}/)` gives `(portal/src/), (cli/src/)`.
   `generators` stays out of the table: its grant is derived from the text as written, and a
   generator names its app, not every root. `paths.driver` and `code_exclude` stay out too: a
   root in the driver's paths overlaps `writable`, and `code_exclude` can't be written with a
   profile that declares `code_paths`.

   This refines answered question 2: `coverage`'s `adds` repeats `--cov=` by `{source}`, because
   pytest-cov takes what it measures only from its arguments, and a variable couldn't reach it
   without a plugin wrapping pytest-cov's own start. A person who writes `--cov=` in `adds` still
   decides what is measured.
3. **`LICTOR_SOURCES` tells the profile's modules the roots, in verification and in the agent.**
   It holds the roots relative to the project, joined by `:` whatever the platform. It goes in the
   environment's fixed variables (`VerificationEnvSpec.env`, set when the configuration is
   resolved), so `command_env` gives it to every command of verification, the survey and
   `prepare`'s questions included; `LICTOR_*` is reserved, so neither the project nor the shell
   that launched Lictor can set it. The agent gets it as it gets `LICTOR_DUE`
   (`ClaudeCLI._prepare_env` drops the caller's and sets the call's), for `lictor_coverage` and
   `lictor_with_src` in its loop, through a field of the task as `due` has: with point 8 every
   member is installed in the agent's copy, so there it matters only for `lictor_coverage`.
   `lictor_project_path`, `lictor_with_src` and `lictor_coverage`
   read it and append each root, in order, behind `site-packages`, as ADR-0019 wants. Absent,
   they use `src`, as now.
4. **One distribution per member.** `lictor_metadata` registers the distribution of each owner of
   a root, the root's project included, with the rule of ADR-0019, point 3 (`[build-system]` and
   `tool.uv.package` not `false`, or `tool.uv.package = true`), each read from its own
   `pyproject.toml`, its dynamic version under its own root: so `version("encina-cli")` and the
   `encina` script's entry point work inside pytest. A virtual root, and a member without a root,
   register nothing. Point 5 of
   ADR-0019 holds per distribution: one finder serves every member, and each distribution answers
   only a search that looks at its own root and locates its files under it.
5. **Preparing.** `python-uv@0.4`'s `prepare` is
   `uv sync --frozen --all-packages --no-install-workspace --no-cache`, for every project:
   `--all-packages` installs every member's dependencies whatever the root is, and
   `--no-install-workspace` installs no member, the root included; without a workspace it
   installs what `--no-install-project` did. A dependency between members
   (`encina-cli = { workspace = true }`) isn't installed: its code is on the path through
   `LICTOR_SOURCES`.
6. **Paths.** `python-uv@0.4` writes `{source}/` in `paths.writable` and `code_paths`, so they
   hold every root and `tests/unit/`. The resolution adds `<owner>/pyproject.toml` of each member
   to `paths.protected`, after the root's and `uv.lock`, from the owners of point 1, not from a
   placeholder: the agent already can't write a `pyproject.toml` (`forbidden_paths`), and the
   entry names it in the prompts. `paths.generated` stays the person's (ADR-0024), and may use
   `{source}`.
7. **What the agent reads.**
    - **`driver_hints`** is reworded around `{source}`: the driver creates the public interface
      in the root of the member it belongs to, and every root is on the path.
    - **`hints`**: the profile's says «El código va en {source}/<paquete>/.», and `init` writes
      it into `lictor.json` with `{source}` as it is, so a member added later is followed; what
      `init` prints is the expanded text. `build_config_from_profile`, unused in `src`, goes.
8. **`doctor` and a new run.**
    - «Raíces del código» says which roots were resolved, and from which file, and with ⚠ each
      member without a root: commit its package's first file for the agent to write there.
    - A member without a root that has a `*.py` file or a folder with `__init__.py` directly in
      it is ✗: its code is outside `src/`, and taking the member's folder as the root would put
      its `pyproject.toml` and `tests/` on the path (answered question 3).
    - Two roots with the same top-level module or package are refused before anything is spent
      (✗, exit 10 in a run), unless the shared name is a directory without `__init__.py` in every
      root (a namespace package): one would hide the other on the path.
    - With a root that is a project, a member the root doesn't reach is ✗: in the agent's copy
      and on the person's machine `uv run` doesn't install it, so verification would see code
      nobody else can import. Reached is read from the `pyproject.toml` files, not the lock: the
      root's `[project].dependencies` and its `dev` group, then each reached member's
      `[project].dependencies`; a requirement is a member when its PEP 508 name, normalised
      (PEP 503), is the member's, whatever its extras or markers. Extras, other groups and default
      groups aren't counted, which is the safe direction. The fix it gives: depend on it from the
      root, or make the root virtual.
9. **The survey walks the members.** A folder that owns a root is not another project:
   `lictor_survey` takes every root, walks the members' folders, and reports `code.dirs` and one
   `metadata` per distribution. `SurveyReport`, `Unexecuted`, `blind_spots` and «Dependencias de la
   verificación» take several, so a member's own `tests/`, which no control runs, is told with
   the changes no control executes, and two test modules with one name in two members are seen
   («Nombres de módulo de los tests»).
10. **`config_fingerprint`** dumps `LictorConfig` and the defences, so the roots enter by
    themselves, and through what they expand to: adding or excluding a member refuses a resume,
    as changing `paths` does.
11. **`python-uv@0.4`, with 0.3 retired.** `retired_versions` says why: «la 0.4 resuelve las
    raíces del código y prepara el entorno de todos los miembros». A project without a workspace
    resolves what 0.3 resolved in every path, command and control; `prepare`, `driver_hints` and
    `sources` are the only differences, and a unit test fixes it against a copy of 0.3's resolved
    configuration and defences, captured before the profile changes
    (`tests/fixtures/python_uv_0_3_resolved.json`; answered question 4).

## Alternatives discarded
- **One root project with both packages under `src/`, and a second manifest for the CLI.** It
  works with 0.3, but the CLI's dependencies are written twice and a test must keep them equal.
- **`sources` written in `lictor.json`.** No case needs it yet; a project that does brings it as a
  question, and ADR-0020 decides whether it is summed or replaced.
- **A member's directory as its root.** It puts the member's `pyproject.toml` and `tests/` on the
  path.
- **Refusing a member whose `src/` doesn't exist at load** (the answer to question 3 as written).
  A member without code (documentation, tools) would block the whole project. Such a member is
  left without a root, and point 8 refuses what the question meant: code at the member's top.
- **A root for a member whose `src/` doesn't exist yet.** A command over it fails: `mypy` exits 2,
  and `types` blocks on HEAD.
- **Installing the members in the environment.** An editable install imports the agent's tree, a
  normal one the base's (ADR-0019).
- **Passing `LICTOR_SOURCES` as `LICTOR_DUE` is passed (`extra_env`).** The roots are constant for
  a run, and only two call sites pass `extra_env`; a fixed variable reaches every command.
- **A second `prepare` for workspaces.** One command installs the same for both shapes.
- **`coverage` taking its roots from `LICTOR_SOURCES`.** See point 2.
- **One `lictor.json` per member.** The scenarios cross the members; one acceptance suite and one
  set of controls verify them together.

## Consequences
- A project without a workspace keeps its paths, commands and controls; its fingerprint changes
  (the profile's reference, its files, `prepare`, `driver_hints`, `sources`), so a run started with
  0.34.0 doesn't resume (no backward compatibility).
- Building and publishing each member, and whether one member may import another, are the
  project's: import-linter through `lictor_with_src` enforces the second.
- A subprocess without pytest still sees neither the roots nor the metadata (ADR-0019, «Límites»).
- Two roots with the same package created during a run aren't refused until the next start; the
  tests see whichever comes first on the path.
- An untracked `src/` exists in the checkout and not in the run's worktree; the start contract
  already asks for a clean tree. A run that empties a member's `src/` changes the fingerprint at
  the next load.
- With a virtual root, `hint_values` finds no `project.requires-python` and `hints` says the
  default, `>=3.12`, whatever the members declare.
- The generic profile doesn't resolve roots: its `code_paths` and commands are the person's.

## How it is checked
- `tests/unit/test_sources.py`: `resolve_sources` without a workspace; with a virtual root; with a
  root that is a project; globs over dot-directories, normalised entries and `exclude` as a glob;
  an empty matched directory skipped; refused: files without `pyproject.toml`, a nested
  workspace, `**`, outside the project, a root with a space; a member and a project root without
  `src/`, left without a root;
  and the expansion of `{source}` in each mode, with final punctuation, and its refusal elsewhere.
- `tests/unit/test_config_classes.py`: the 0.3 fixture against a project without a workspace;
  `python-uv@0.3` exits 10 with its reason; `LICTOR_SOURCES` in `command_env`.
- `tests/unit/test_lictor_project_path.py`, `test_lictor_metadata.py` and the tests of
  `lictor_with_src`, `lictor_coverage` and `lictor_survey`: two roots, the variable absent, one
  distribution per member answering for its own root, a survey across members;
  `test_profile_modules_python39.py` keeps them valid on 3.9.
- `tests/unit/test_preconditions.py`: «Raíces del código», two roots with one package and with a
  namespace package, a member without a root and a flat one, a member the root doesn't reach
  (each row of what counts as reached), and a member's `tests/`.
- A smoke case: a workspace of two members, one importing the other, through `lictor init`,
  `doctor` and a scenario per member.
- A real pass: Encina Cloud's first milestone.
