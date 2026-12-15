# Contributing to Lictor

How we work on Lictor together. What the code must respect (architecture, constraints, style)
is in [AGENTS.md](AGENTS.md); this file is the process around it.

## Language

The process is in English: commits, pull requests, issues, reviews, this file and new ADRs.
What Lictor shows to its users (CLI output, error messages, event data, reports) is still in
Spanish; translating the product is its own decision. Scenarios are in whatever language their
author writes them: Gherkin's `# language:` header picks it, and Lictor keeps it as written.

Older commits, ADRs and documents stay in Spanish. They aren't translated in passing.

## Branches and pull requests

- `master` is protected: every change goes through a pull request, and the `CI passed` check
  must be green.
- One branch per change, named by its kind: `feat/…`, `fix/…`, `docs/…`, `refactor/…`,
  `test/…`, `chore/…`.
- Open every pull request against `master`. Don't stack pull requests: merging the base with its
  branch deleted closes the one that depended on it.
- Keep a pull request to one change. Its description says what changes, why, and how it was
  checked.

## Commits

[Conventional Commits](https://www.conventionalcommits.org/), in English:

```
feat(web): link to the changelog from the footer
fix: `lictor conventions --reviewed` keeps the format of lictor.json
```

The scope is optional. A commit that changes behavior updates its tests, and its mechanism's file
in `docs/internals/` when it changes how a mechanism works.

A finding's test goes to the lowest level that proves it: a row of a domain table, a use case or
the graph with fakes, a plugin's table, an adapter's contract. End to end, a case of
`tests/integration/repro/`, is only for a mechanism that didn't exist, and comes with its class
(see [docs/internals/repro.md](docs/internals/repro.md)): a pull request runs one case per class.

## Before opening a pull request

Run what fails fast, once (see «What to run and when» in [AGENTS.md](AGENTS.md)):

```bash
uv run lictor check --level L1,L2,L4
uv run pytest tests -n auto -q -m smoke
```

Don't run the whole `repro` suite or a `lictor check` without `--level` locally: it takes over
45 minutes, and the CI runs it.

For a change in `site/`:

```bash
cd site
npm ci
npm run format:check
npm run build
npx playwright test
```

The visual baselines are made in the CI's Playwright container: rebuild them with
`npm run test:visual:update`, never from a local browser.

A pull request that touches only `site/` doesn't run the Python suite: `ci.yml` skips it, `CI
passed` still reports, and `web.yml` builds and tests the site. Anything else in the same pull
request, `pyproject.toml` included, runs the whole suite.

## Review and merge

- A pull request needs the approval of a code owner ([.github/CODEOWNERS](.github/CODEOWNERS))
  before it's merged. Only the maintainer can skip it, for their own pull requests.
- The maintainer merges, with a merge commit, and the branch is deleted on merge.
- Address review comments with new commits rather than force-pushing, so the review can follow
  what changed.

## Releases

Only the maintainer tags. Pushing a `vX.Y.Z` tag on a commit of `master` runs the full suite and
publishes to PyPI, after approval in the `release` environment. Tags `v*` are protected: nobody
else can create, move or delete them.
