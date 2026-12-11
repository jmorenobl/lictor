# Projects with several packages: uv workspaces in `python-uv`

**Status:** decided, 2026-12-11, in [ADR-0027](../adr/ADR-0027-uv-workspaces.md); its open
questions answered the same day. The ADR is what holds: it adds the driver's hints, the agent's
commands, the survey across members, `--all-packages` and the members a project root must reach;
`coverage` repeats `--cov=` by `{source}`, and a flat member is refused by `doctor`, not at load.

The question: a repository holds two Python distributions with different dependencies, such as a
Django portal and a light CLI that is published on its own. The right shape for it is a
[uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/), with one `pyproject.toml`
per member and a single `uv.lock`. How would `python-uv` support that, without changing anything
for the projects it already supports?

## 0. The evidence

Encina Cloud, a self-hosted cloud, is about to start with Lictor. Its code is a Django portal
(Django, Ninja, Procrastinate) and the `encina` CLI. The CLI is distributed to end users and must
not pull in Django. The scenarios act through the API, through the CLI and through the portal's
pages, so the acceptance tests import both.

The layout that fits the project is a workspace:

```
encina-cloud/
├── pyproject.toml          # virtual root: [tool.uv.workspace], dev groups, no [project]
├── uv.lock
├── lictor.json
├── features/
├── tests/{unit,acceptance}/
├── portal/
│   ├── pyproject.toml      # encina-portal
│   └── src/encina_portal/
└── cli/
    ├── pyproject.toml      # encina-cli, script `encina`
    └── src/encina_cli/
```

`python-uv@0.3` can't verify it as it is, because it assumes one code root, `src/`, and one
distribution, the root's:

| Where | What it assumes |
|:--|:--|
| `python-uv.json`: `paths.writable`, `code_paths`, `hints` | `src/` |
| `python-uv.json`: `types`, `complexity`, `duplication`, `api`, `coverage`, `survey` | `src` in the command |
| `verification.prepare` | `--no-install-project`, which in a workspace still installs every member, as an editable package |
| `lictor_project_path.py` | appends `<root>/src`, and its metadata finder looks only there |
| `lictor_metadata.py` | reads the root's `pyproject.toml`, and finds a module under `src/` or the root |
| `lictor_with_src.py`, `lictor_coverage.py` | `src`, and `--cov=src` by default |

The workaround is a single root project with `src/encina_portal` and `src/encina_cli`, and a second
packaging manifest for the CLI. It works with Lictor as it is, but the CLI's dependencies are then
written twice (in the root's group and in the manifest), and a test has to keep them equal. The
project would be choosing its shape to suit its harness.

## 1. The idea: code roots, resolved by the profile

One notion, **code roots** (`sources`), replaces every literal `src`. A project without a workspace
resolves to `["src"]`, and every command, path and hint comes out as it does in 0.3.

1. **Resolving them.** The profile reads the root `pyproject.toml` without running anything, as
   `lictor_metadata` already does:
    - without `[tool.uv.workspace]`: `["src"]`;
    - with it: `<member>/src` for each member that `members` and `exclude` name (globs, as uv
      reads them), plus `src` if the root is a project itself and has one.

    A member without `src/` doesn't load (answered question 3).
2. **One variable for the commands.** `{sources}` expands to the roots separated by spaces, as
   `{out}` expands today: `uv run mypy {sources}`,
   `lictor_complexity {sources} --out {out}`. `coverage` needs one `--cov=` per root, and takes
   them from `LICTOR_SOURCES` (answered question 2).
3. **One variable for the modules.** Every command runs with `LICTOR_SOURCES`, the roots relative
   to the project, separated by `:`, like `LICTOR_DUE` (ADR-0026). `LICTOR_*` is already
   reserved, so a project can't set it. `lictor_project_path`, `lictor_with_src` and
   `lictor_coverage` read it and append each root in order, all behind `site-packages`, as
   ADR-0019 wants.
4. **One distribution per member.** `lictor_metadata` registers the distribution of each member
   with a `[build-system]`, read from that member's `pyproject.toml`: names, versions and entry
   points, so `version("encina-cli")` and the `encina` script's entry point work inside pytest. A
   virtual root registers nothing. `_module_files` looks under the member's root.
5. **Preparing.** With a workspace, `prepare` runs `uv sync --frozen --no-install-workspace
   --no-cache`, which installs no member, the root included. The dependencies
   between members (`encina-cli = { workspace = true }`) aren't installed either: their code is
   on the path through `LICTOR_SOURCES`. Without a workspace, `prepare` stays as it is.
6. **Paths.** From the roots come:
    - `paths.writable` and `code_paths`: every root, plus `tests/unit/` at the root;
    - `paths.protected`: each member's `pyproject.toml`, added to the root's and to `uv.lock`;
    - `hints`: «El código va en portal/src/<paquete>/ y en cli/src/<paquete>/».

    `paths.generated` stays the person's (ADR-0024): `portal/src/*/migrations`.
7. **`doctor`.**
    - It says which roots it resolved and from which file.
    - It refuses two roots with the same top-level package, since one would hide the other on the
      path.
    - It warns of a member's own `tests/` that no control runs, with the existing «Lo que los
      controles no ven».
8. **`config_fingerprint`.** It includes the resolved roots. Adding a member refuses a resume, as
   changing `paths` does.

## 2. What doesn't change

- A project without a workspace resolves to exactly the configuration of 0.3. A unit test fixes
  it: the resolved configuration of the smoke project, before and after.
- Acceptance and unit tests stay at the root, with one `lictor.json`. A `lictor.json` per member
  is out of scope.
- Building and publishing each member is the project's concern, not Lictor's.
- Whether one member may import another is the project's to enforce, for instance with
  import-linter launched through `lictor_with_src`.
- The external services a project's acceptance needs are already reachable: a project adds their
  variables to `verification.inherit`, which sums with the profile's (ADR-0020). Whether `doctor`
  should check that they answer is a separate idea.

## 3. Answered questions

Answered by the maintainer on 2026-12-11, before this becomes an ADR:

1. **`sources` is only resolved, for now.** `lictor.json` can't write it. A person who needs
   roots without a workspace (`src` and `scripts`) brings it as a new question, and ADR-0020
   decides whether it is summed or replaced.
2. **`coverage` repeats `--cov=` by reading `LICTOR_SOURCES`.** `lictor_coverage` and the
   coverage control's `adds` take one `--cov=` per root from the variable, so no command needs a
   new syntax. A person who writes `--cov=` in `adds` still decides what is measured.
3. **Flat members are refused.** A member without `src/` makes the configuration fail to load,
   with a message that names it. Taking the member's directory as its root would put
   `pyproject.toml` and `tests/` on the path, which is what `src/` exists to avoid.
4. **It is `python-uv@0.4`, with 0.3 retired.** A project without a workspace resolves to the
   same configuration, and the unit test of point 2 of «What doesn't change» fixes that. The new
   version still says that the profile now resolves its roots.

## 4. How it would be checked

- Unit tests of the resolution: no workspace, a virtual root, a root that is a project too,
  `exclude`, a member without `src/`, and two roots with the same package.
- A smoke case with a workspace of two members, one of them importing nothing from the other, run
  end to end by `lictor init`, `doctor` and a scenario per member.
- The profile's modules keep running on Python 3.9 (`test_profile_modules_python39.py`).
- A real pass: Encina Cloud's first milestone.
