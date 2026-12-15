"""Say whether a change needs the Python suite, anything outside `site/` does, and which layer.

The website (`site/`) has its own workflow, `web.yml`, which builds and tests it. A pull request or
a push to master that changes nothing else would run the whole suite for nothing, macOS included,
and wait for runners another run holds (PR #87 waited 34 min, most of it queued). This script tells
`ci.yml`'s `changes` job, which the heavy jobs depend on.

It writes `suite=true` or `suite=false` for `$GITHUB_OUTPUT`, and the layer the event runs
(`layer=draft`, `pr` or `master`). It fails towards the suite: only a diff git computed, that isn't
empty and whose every path is under `site/`, says `false`. A diff git can't compute (a force-push
whose `before` is gone), an event with no base (`workflow_dispatch`) or a new branch all say
`true`. A rename counts both its source and its destination (`--no-renames`), so moving a file out
of `site/` or into it runs the suite.

What it compares: on a pull request, the merge commit GitHub tests (`refs/pull/<n>/merge`, what
`actions/checkout` checks out) against its first parent, the base it was merged into, so a stale
`base.sha` or a force-push can't hide a file; on a push, `github.event.before` against HEAD. It
needs the whole history (`fetch-depth: 0`).

The layer: a push (to master, the only branch `ci.yml` runs on) is `master`, which runs only what a
pull request didn't (macOS), since the ruleset requires a branch up to date with master before its
merge; a draft pull request is `draft`, the fast gates alone; any other event is `pr`, the whole
pull request's layer, so an event nobody foresaw runs more, never less.

Usage: EVENT=<event> BEFORE=<sha before a push> DRAFT=<true|false> python3 scripts/ci_changes.py
"""

import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence

# What only the website reads. Nothing else goes here: the website reads `pyproject.toml` for its
# version, but the suite doesn't read the website, and `web.yml` runs on `pyproject.toml` already.
SKIPPABLE = ("site/",)
NO_COMMIT = frozenset("0")

Git = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def needs_suite(paths: Sequence[str]) -> bool:
    """Whether these changed paths need the suite: no paths, or one outside `SKIPPABLE`, do."""
    return not paths or any(not path.startswith(SKIPPABLE) for path in paths)


def revisions(event: str, before: str) -> tuple[str, str] | None:
    """What to compare for the event, or None when there is no base to compare with."""
    if event == "pull_request":
        return "HEAD^1", "HEAD"
    if event == "push" and before and set(before) != NO_COMMIT:
        return before, "HEAD"
    return None


def changed_paths(event: str, before: str, git: Git) -> list[str] | None:
    """The paths the change touches, or None if git can't say."""
    compared = revisions(event, before)
    if compared is None:
        return None
    diff = git(["git", "diff", "--name-only", "--no-renames", "-z", *compared])
    if diff.returncode != 0:
        return None
    return [path for path in diff.stdout.split("\0") if path]


def layer(event: str, draft: str) -> str:
    """The layer of the suite the event runs: `master`, `draft`, or else the whole `pr`."""
    if event == "push":
        return "master"
    if event == "pull_request" and draft == "true":
        return "draft"
    return "pr"


def _git(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(args), capture_output=True, text=True, check=False)


def main(env: Mapping[str, str], git: Git = _git) -> int:
    event, before = env.get("EVENT", ""), env.get("BEFORE", "")
    paths = changed_paths(event, before, git)
    suite = paths is None or needs_suite(paths)
    if paths is None:
        print(f"No hay diff que leer ({event or 'sin evento'}): suite entera.", file=sys.stderr)
    else:
        outside = [path for path in paths if not path.startswith(SKIPPABLE)]
        print(
            f"{len(paths)} ficheros cambiados, {len(outside)} fuera de site/: "
            + ("suite entera." if suite else "solo la web, la suite se salta."),
            file=sys.stderr,
        )
    print(f"suite={'true' if suite else 'false'}")
    print(f"layer={layer(event, env.get('DRAFT', ''))}")
    return 0


if __name__ == "__main__":
    sys.exit(main(os.environ))
