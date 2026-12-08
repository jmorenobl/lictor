"""Which change of `.git/config` Lictor guards (S22 of 0.25.0)."""

import pytest

from lictor.domain.git_config import (
    changed_keys,
    config_change_text,
    config_entries,
    guarded_control_file,
    inert_key,
    watched,
)


@pytest.mark.parametrize(
    ("name", "guarded"),
    [
        # Another tool writes it to exclude its worktrees; nothing verified reads it.
        ("info/exclude", False),
        # The rest of `info/` decides what git sees or captures.
        ("info/attributes", True),
        ("info/grafts", True),
        ("info/sparse-checkout", True),
        # The name is matched whole.
        ("info/exclude.tmp", True),
        ("info/exclude/x", True),
        ("exclude", True),
        ("hooks/pre-commit", True),
        ("config", True),
        ("HEAD", True),
    ],
)
def test_only_info_exclude_is_left_to_whoever_writes_it(name: str, guarded: bool) -> None:
    assert guarded_control_file(name) is guarded


@pytest.mark.parametrize(
    ("key", "inert"),
    [
        # What an editor writes under the branch it just created.
        ("branch.lictor/iva.vscode-merge-base", True),
        # A branch of the person's, whatever git reads of it.
        ("branch.feat.remote", True),
        ("branch.feat.mergeoptions", True),
        # The run's own branch: what git reads of it is guarded.
        ("branch.lictor/iva.remote", False),
        ("branch.lictor/iva.merge", False),
        ("branch.lictor/iva.mergeoptions", False),
        ("branch.lictor/iva.rebase", False),
        ("branch.lictor/iva.pushremote", False),
        ("branch.lictor/iva.description", False),
        # A branch whose name has dots is still a subsection.
        ("branch.v1.2.vscode-merge-base", True),
        ("branch.lictor/v1.2.merge", False),
        # Outside a branch's section, everything.
        ("core.hookspath", False),
        ("remote.origin.url", False),
        ("include.path", False),
        ("filter.x.clean", False),
        ("branch.autosetupmerge", False),
    ],
)
def test_only_a_branch_s_section_can_be_inert(key: str, inert: bool) -> None:
    branch = "lictor/v1.2" if "v1.2" in key and "lictor/" in key else "lictor/iva"

    assert inert_key(key, branch) is inert


def test_with_a_detached_head_every_branch_section_is_another_branch_s() -> None:
    assert inert_key("branch.lictor/iva.merge", "") is True


def test_the_listed_config_reads_keys_values_and_keys_without_a_value() -> None:
    listed = "core.bare\nfalse\0branch.x.flag\0remote.origin.url\nhttps://a\nb\0"

    assert config_entries(listed) == (
        ("core.bare", "false"),
        ("branch.x.flag", None),
        ("remote.origin.url", "https://a\nb"),
    )
    assert config_entries("") == ()
    # Fable's M1 of the PR: `[core] bare` is true and `bare =` is false; they differ.
    assert changed_keys(config_entries("core.bare\0"), config_entries("core.bare\n\0"), "x") == (
        "core.bare",
    )


def test_what_is_watched_and_what_changed_leave_the_inert_out() -> None:
    before = (("core.bare", "false"), ("branch.lictor/iva.remote", "origin"))
    after = (
        ("core.bare", "false"),
        ("core.hookspath", "/srv/h"),
        ("branch.lictor/iva.remote", "otro"),
        ("branch.lictor/iva.vscode-merge-base", "origin/main"),
        ("branch.feat.remote", "origin"),
    )

    assert watched(after, "lictor/iva") == (
        ("branch.lictor/iva.remote", "otro"),
        ("core.bare", "false"),
        ("core.hookspath", "/srv/h"),
    )
    # Fable's M2 of the PR: moving a section changes no key, so nothing to hash differently.
    assert watched(tuple(reversed(after)), "lictor/iva") == watched(after, "lictor/iva")
    # By key only: a key's values keep their order, whatever they are.
    repeated = (("remote.o.fetch", "b"), ("core.x", None), ("remote.o.fetch", "a"), ("core.x", ""))
    assert watched(repeated, "lictor/iva") == (
        ("core.x", None),
        ("core.x", ""),
        ("remote.o.fetch", "b"),
        ("remote.o.fetch", "a"),
    )
    assert changed_keys(before, after, "lictor/iva") == (
        "branch.lictor/iva.remote",
        "core.hookspath",
    )
    assert changed_keys(before, before, "lictor/iva") == ()


def test_a_key_repeated_counts_by_all_its_values_in_order() -> None:
    before = (("remote.origin.fetch", "a"), ("remote.origin.fetch", "b"))
    after = (("remote.origin.fetch", "b"), ("remote.origin.fetch", "a"))

    assert changed_keys(before, after, "x") == ("remote.origin.fetch",)


def test_a_changed_config_names_its_keys() -> None:
    assert config_change_text(["core.hookspath"]) == ".git/config (core.hookspath)"
    assert config_change_text([]) == ".git/config"
    assert config_change_text(["a", "b", "c", "d", "e"]) == ".git/config (a, b, c, d, e)"
    assert (
        config_change_text(["a", "b", "c", "d", "e", "f"]) == ".git/config (a, b, c, d, e y 1 más)"
    )
    assert config_change_text(["a", "b", "c", "d", "e", "f", "g"]) == (
        ".git/config (a, b, c, d, e y 2 más)"
    )
