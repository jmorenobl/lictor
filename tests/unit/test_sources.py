"""A project's code roots, resolved from its workspace (ADR-0027, point 1)."""

import json
from pathlib import Path

import pytest

from lictor.adapters.config.loader import DEFAULT_PROFILES_DIR, load_config, load_profile
from lictor.adapters.config.sources import read_sources
from lictor.domain.errors import ConfigError
from lictor.domain.sources import (
    PROJECT_OWNER,
    Candidate,
    Member,
    Root,
    Sources,
    SourcesFacts,
    TopModule,
    WorkspaceRoot,
    WorkspaceTable,
    expand_command,
    expand_paths,
    expand_text,
    is_member,
    member_depths,
    placeholder_message,
    requirement_name,
    resolve_sources,
    single_root,
    sources_check,
    sources_value,
    unreached_members,
    workspace_table,
)

VIRTUAL = WorkspaceRoot(file="pyproject.toml", root="src", is_project=False, has_src=False)
WHERE = "[tool.uv.workspace] de pyproject.toml"


def _member(path: str, *, src: bool = True) -> Candidate:
    return Candidate(path=path, has_file=True, has_src=src, has_files=True)


def _resolve(
    members: tuple[str, ...],
    candidates: list[Candidate],
    exclude: tuple[str, ...] = (),
    project: WorkspaceRoot = VIRTUAL,
) -> Sources:
    return resolve_sources(WorkspaceTable(members, exclude), candidates, project)


# The domain: what is a member, and what root it has.


def test_without_a_workspace_the_root_is_the_profiles_whether_or_not_it_exists() -> None:
    assert single_root("src") == Sources(roots=(Root("src", PROJECT_OWNER),))
    assert single_root("src").paths == ("src",)


def test_each_member_has_its_src_sorted_by_path() -> None:
    sources = _resolve(("portal", "cli"), [_member("portal"), _member("cli")])

    assert sources.roots == (Root("cli/src", "cli"), Root("portal/src", "portal"))
    assert sources.workspace == "pyproject.toml"
    assert sources.without_root == ()


def test_a_root_that_is_a_project_comes_first() -> None:
    project = WorkspaceRoot(file="pyproject.toml", root="src", is_project=True, has_src=True)

    sources = _resolve(("cli",), [_member("cli")], project=project)

    assert sources.paths == ("src", "cli/src")


def test_a_project_root_without_src_and_a_member_without_it_have_no_root() -> None:
    project = WorkspaceRoot(file="pyproject.toml", root="src", is_project=True, has_src=False)

    sources = _resolve(("cli", "docs"), [_member("cli"), _member("docs", src=False)], (), project)

    assert sources.paths == ("cli/src",)
    assert sources.without_root == (PROJECT_OWNER, "docs")


def test_a_virtual_root_owns_no_root_even_with_a_src() -> None:
    virtual = WorkspaceRoot(file="pyproject.toml", root="src", is_project=False, has_src=True)

    assert _resolve(("cli",), [_member("cli")], project=virtual).paths == ("cli/src",)


@pytest.mark.parametrize(
    ("path", "pattern", "matches"),
    [
        ("packages/a", "packages/*", True),
        ("packages/.hidden", "packages/*", True),
        ("packages/a/b", "packages/*", False),
        ("packages", "packages/*", False),
        ("packages/b1", "packages/[b]*", True),
        ("packages/a", "packages/[!a]*", False),
        ("portal", "{portal,cli}", False),
        ("Portal", "portal", False),
    ],
)
def test_a_pattern_matches_folder_by_folder(path: str, pattern: str, matches: bool) -> None:
    assert is_member(path, WorkspaceTable((pattern,))) is matches


def test_exclude_is_a_glob_too() -> None:
    table = WorkspaceTable(("packages/*",), ("packages/[b]*",))

    assert is_member("packages/a", table)
    assert not is_member("packages/b1", table)


def test_only_the_named_members_count() -> None:
    sources = _resolve(("portal",), [_member("portal"), _member("cli")])

    assert sources.paths == ("portal/src",)


def test_an_empty_folder_or_a_hidden_one_without_the_file_is_skipped() -> None:
    empty = Candidate(path="packages/new", has_file=False, has_files=False)
    hidden = Candidate(path="packages/.cache", has_file=False, has_files=True)

    sources = _resolve(("packages/*",), [empty, hidden, _member("packages/a")])

    assert sources.paths == ("packages/a/src",)


def test_a_folder_with_files_and_without_the_file_is_refused_as_the_tool_refuses_it() -> None:
    build = Candidate(path="build", has_file=False, has_files=True)

    with pytest.raises(ConfigError, match=r"build casa con members .* no pyproject.toml"):
        _resolve(("*",), [build])


def test_a_nested_workspace_is_refused() -> None:
    nested = Candidate(path="cli", has_file=True, has_src=True, has_workspace=True)

    with pytest.raises(ConfigError, match="cli declara un workspace propio"):
        _resolve(("cli",), [nested])


def test_a_root_that_needs_quotes_is_refused() -> None:
    with pytest.raises(ConfigError, match=r"'mi cli/src' .* caracteres"):
        _resolve(("*",), [_member("mi cli")])


@pytest.mark.parametrize(
    ("written", "normalized"),
    [(["./cli"], ("cli",)), (["cli/"], ("cli",)), (["./packages/*/"], ("packages/*",))],
)
def test_entries_are_normalized(written: list[str], normalized: tuple[str, ...]) -> None:
    assert workspace_table({"members": written}, WHERE).members == normalized


@pytest.mark.parametrize(
    ("written", "says"),
    [
        (["../other"], "sale del proyecto"),
        (["/abs/cli"], "sale del proyecto"),
        (["packages/**"], r"usa \*\*"),
    ],
)
def test_a_pattern_outside_the_project_or_with_two_stars_is_refused(
    written: list[str], says: str
) -> None:
    with pytest.raises(ConfigError, match=says):
        workspace_table({"members": written}, WHERE)

    with pytest.raises(ConfigError, match=says):
        workspace_table({"members": ["cli"], "exclude": written}, WHERE)


@pytest.mark.parametrize(
    "table", [{"members": "cli"}, {"members": ["cli", 3]}, {"exclude": [None]}, ["cli"]]
)
def test_a_table_of_the_wrong_shape_is_refused(table: object) -> None:
    with pytest.raises(ConfigError, match=r"\[tool.uv.workspace\]"):
        workspace_table(table, WHERE)


def test_other_keys_of_the_table_decide_no_member() -> None:
    assert workspace_table({"members": ["cli"], "sources": {}}, WHERE) == WorkspaceTable(("cli",))


def test_the_depth_to_list_is_the_longest_pattern() -> None:
    assert member_depths(WorkspaceTable(("cli", "packages/*"))) == 2
    assert member_depths(WorkspaceTable(())) == 0


# The adapter: what it reads of the disk.

SPEC = load_profile("python-uv").sources


def _project(root: Path, pyproject: str, members: dict[str, str | None]) -> Path:
    """A project with its root file and, for each member, its file (None: none) and code."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    for path, text in members.items():
        folder = root / path
        (folder / "src" / folder.name.replace("-", "_")).mkdir(parents=True)
        (folder / "src" / folder.name.replace("-", "_") / "__init__.py").write_text("")
        if text is not None:
            (folder / "pyproject.toml").write_text(text, encoding="utf-8")
    return root


MEMBER = '[project]\nname = "m"\nversion = "0.1.0"\n'
WORKSPACE = '[tool.uv.workspace]\nmembers = ["portal", "cli"]\n'


def _read(root: Path) -> Sources:
    assert SPEC is not None
    return read_sources(SPEC, root)


def test_a_project_without_the_table_or_the_file_has_the_profiles_root(tmp_path: Path) -> None:
    assert _read(tmp_path) == single_root("src")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    assert _read(tmp_path) == single_root("src")


def test_a_virtual_workspace_resolves_each_members_src(tmp_path: Path) -> None:
    root = _project(tmp_path, WORKSPACE, {"portal": MEMBER, "cli": MEMBER})

    assert _read(root).roots == (Root("cli/src", "cli"), Root("portal/src", "portal"))


def test_a_root_project_with_code_comes_first(tmp_path: Path) -> None:
    root = _project(
        tmp_path, '[project]\nname = "r"\n' + WORKSPACE, {"portal": MEMBER, "cli": MEMBER}
    )
    (root / "src" / "r").mkdir(parents=True)
    (root / "src" / "r" / "__init__.py").write_text("")

    assert _read(root).paths == ("src", "cli/src", "portal/src")


def test_a_src_without_files_is_no_root(tmp_path: Path) -> None:
    root = _project(tmp_path, '[project]\nname = "r"\n' + WORKSPACE, {"portal": MEMBER})
    (root / "src").mkdir()
    (root / "cli" / "src").mkdir(parents=True)
    (root / "cli" / "pyproject.toml").write_text(MEMBER, encoding="utf-8")

    sources = _read(root)

    assert sources.paths == ("portal/src",)
    assert sources.without_root == (PROJECT_OWNER, "cli")


def test_globs_reach_dot_folders_and_skip_hidden_ones_without_the_file(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        '[tool.uv.workspace]\nmembers = ["packages/*"]\nexclude = ["packages/[b]*"]\n',
        {"packages/a": MEMBER, "packages/.dot": MEMBER, "packages/b1": MEMBER},
    )
    (root / "packages" / ".cache").mkdir()
    (root / "packages" / ".cache" / "x").write_text("")
    (root / "packages" / "empty").mkdir()

    assert _read(root).paths == ("packages/.dot/src", "packages/a/src")


def test_a_matched_folder_with_files_and_no_file_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, '[tool.uv.workspace]\nmembers = ["*"]\n', {"cli": MEMBER})
    (root / "build").mkdir()
    (root / "build" / "x").write_text("")

    with pytest.raises(ConfigError, match="build casa con members"):
        _read(root)


def test_a_nested_workspace_on_disk_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path, WORKSPACE, {"portal": MEMBER, "cli": MEMBER + WORKSPACE})

    with pytest.raises(ConfigError, match="cli declara un workspace propio"):
        _read(root)


@pytest.mark.parametrize("broken", ["portal", "."])
def test_a_file_that_isnt_toml_is_refused(tmp_path: Path, broken: str) -> None:
    root = _project(tmp_path, WORKSPACE, {"portal": MEMBER, "cli": MEMBER})
    (root / broken / "pyproject.toml").write_text("[project\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=r"No se pudo leer .*pyproject.toml"):
        _read(root)


def test_a_symlinked_member_folder_isnt_followed(tmp_path: Path) -> None:
    root = _project(tmp_path / "p", '[tool.uv.workspace]\nmembers = ["*"]\n', {"cli": MEMBER})
    outside = _project(tmp_path / "outside", "", {"elsewhere": MEMBER})
    (root / "linked").symlink_to(outside / "elsewhere", target_is_directory=True)

    assert _read(root).paths == ("cli/src",)


# Loading: the roots reach the resolved configuration, and no person writes them.


def _workspace_project(root: Path) -> Path:
    project = _project(root, WORKSPACE, {"portal": MEMBER, "cli": MEMBER})
    (project / "lictor.json").write_text(json.dumps({"profile": "python-uv@0.5"}), encoding="utf-8")
    return project


def test_loading_a_workspace_keeps_its_roots(tmp_path: Path) -> None:
    config = load_config(_workspace_project(tmp_path))

    assert config.sources is not None
    assert config.sources.domain().paths == ("cli/src", "portal/src")
    assert config.sources.workspace == "pyproject.toml"


def test_a_person_cant_write_the_roots(tmp_path: Path) -> None:
    project = _workspace_project(tmp_path)
    (project / "lictor.json").write_text(
        json.dumps({"profile": "python-uv@0.5", "sources": {"root": "lib"}}), encoding="utf-8"
    )

    with pytest.raises(ConfigError, match="sources"):
        load_config(project)


def test_a_profile_without_sources_resolves_none() -> None:
    generic = load_profile("generic", DEFAULT_PROFILES_DIR)

    assert generic.sources is None


# `{source}` (ADR-0027, point 2).

TWO = ("portal/src", "cli/src")


@pytest.mark.parametrize(
    ("command", "expanded"),
    [
        ("uv run mypy {source}", "uv run mypy portal/src cli/src"),
        ("pytest --cov={source} -q", "pytest --cov=portal/src --cov=cli/src -q"),
        ("x {source} --out {out}", "x portal/src cli/src --out {out}"),
        ("for d in {source}; do", "for d in portal/src; cli/src; do"),
        ("uv run ruff check", "uv run ruff check"),
    ],
)
def test_a_command_repeats_each_word_once_per_root(command: str, expanded: str) -> None:
    assert expand_command(command, TWO) == expanded


def test_with_one_root_a_command_is_as_if_src_were_written() -> None:
    assert expand_command("uv run mypy {source}", ("src",)) == "uv run mypy src"


def test_a_list_of_paths_gets_one_entry_per_root_without_repeating() -> None:
    paths = ["{source}/", "tests/unit/", "portal/src/", "{source}/*/migrations"]

    assert expand_paths(paths, TWO) == [
        "portal/src/",
        "cli/src/",
        "tests/unit/",
        "portal/src/*/migrations",
        "cli/src/*/migrations",
    ]


@pytest.mark.parametrize(
    ("text", "expanded"),
    [
        (
            "El código va en {source}/<paquete>/.",
            "El código va en portal/src/<paquete>/, cli/src/<paquete>/.",
        ),
        ("en {source}/, con", "en portal/src/, cli/src/, con"),
        ("raíces: {source}...", "raíces: portal/src, cli/src..."),
        ("(`{source}/`)", "(`portal/src/`), (`cli/src/`)"),
        ("sin raíz", "sin raíz"),
    ],
)
def test_a_text_lists_the_roots_with_its_final_punctuation_once(text: str, expanded: str) -> None:
    assert expand_text(text, TWO) == expanded


def test_with_one_root_a_text_is_as_if_src_were_written() -> None:
    assert expand_text("va en {source}/<paquete>/.", ("src",)) == "va en src/<paquete>/."


def test_the_variable_joins_the_roots_with_a_colon() -> None:
    assert sources_value(TWO) == "portal/src:cli/src"


def test_a_workspace_without_any_root_is_refused() -> None:
    with pytest.raises(ConfigError, match=r"Ningún miembro .* tiene código en src/"):
        _resolve(("docs",), [_member("docs", src=False)])


# What `doctor` says of the roots (ADR-0027, point 8).

TWO_SOURCES = Sources(
    roots=(Root("cli/src", "cli"), Root("portal/src", "portal")),
    without_root=("docs",),
    workspace="pyproject.toml",
)


_MODULES = {"cli/src": (TopModule("encina_cli"),), "portal/src": (TopModule("portal"),)}


def _facts(
    modules: dict[str, tuple[TopModule, ...]] = _MODULES,
    flat: tuple[str, ...] = (),
    root_requires: tuple[str, ...] | None = None,
    members: tuple[Member, ...] = (),
) -> SourcesFacts:
    return SourcesFacts(TWO_SOURCES, modules, flat, root_requires, members)


def test_the_check_names_the_roots_and_warns_of_a_member_without_one() -> None:
    detail, warnings, problems = sources_check(_facts())

    assert detail == "cli/src, portal/src (del workspace de pyproject.toml)"
    assert warnings == (
        "docs no tiene código en src/, así que no tiene raíz: confirma el primer fichero de su "
        "paquete (docs/src/<paquete>/__init__.py) para que el agente escriba ahí.",
    )
    assert problems == ()


def test_a_flat_member_stops_the_run_instead_of_warning() -> None:
    _, warnings, problems = sources_check(_facts(flat=("docs",)))

    assert warnings == ()
    assert len(problems) == 1
    assert problems[0].startswith("docs tiene código fuera de src/ y ninguna raíz")


@pytest.mark.parametrize(
    ("cli", "portal", "shared"),
    [
        (TopModule("acme"), TopModule("acme"), True),
        (TopModule("acme", namespace=True), TopModule("acme"), True),
        (TopModule("acme", namespace=True), TopModule("acme", namespace=True), False),
        (TopModule("cli"), TopModule("portal"), False),
    ],
)
def test_two_roots_with_one_module_stop_the_run_unless_a_namespace_in_both(
    cli: TopModule, portal: TopModule, shared: bool
) -> None:
    facts = _facts(modules={"cli/src": (cli,), "portal/src": (portal,)})

    _, _, problems = sources_check(facts)

    assert bool(problems) is shared
    if shared:
        assert problems[0].startswith("acme está en varias raíces (cli/src, portal/src)")


@pytest.mark.parametrize(
    ("root_requires", "cli_requires", "unreached"),
    [
        (["encina-portal"], ["encina-cli"], ()),  # through another member
        (["Encina_Portal[x] ; python_version >= '3.0'", "encina.cli>=1"], [], ()),
        (["encina-portal"], [], ("cli",)),
        ([], [], ("cli", "portal")),
    ],
)
def test_a_project_root_must_reach_every_member(
    root_requires: list[str], cli_requires: list[str], unreached: tuple[str, ...]
) -> None:
    members = (
        Member("cli", "encina-cli"),
        Member("portal", "encina-portal", tuple(cli_requires)),
    )

    assert unreached_members(root_requires, members) == unreached


def test_a_member_a_project_root_doesnt_reach_stops_the_run() -> None:
    facts = _facts(root_requires=(), members=(Member("cli", "encina-cli"),))

    _, _, problems = sources_check(facts)

    assert problems == (
        "La raíz es un proyecto y no depende de cli: fuera de Lictor no se instala, y la "
        "verificación vería código que nadie más puede importar. Añádelo a sus dependencias "
        "({ workspace = true }), o haz la raíz virtual (sin [project])",
    )


def test_a_virtual_root_reaches_every_member() -> None:
    assert sources_check(_facts(members=(Member("cli", "encina-cli"),)))[2] == ()


@pytest.mark.parametrize(
    ("requirement", "name"),
    [("Foo_Bar[x]>=1 ; python_version < '4'", "foo-bar"), ("a.b", "a-b"), ("  ", None)],
)
def test_a_requirement_is_named_as_pep_503_compares_it(requirement: str, name: str | None) -> None:
    assert requirement_name(requirement) == name


def test_a_placeholder_out_of_place_says_why_by_what_the_profile_resolves() -> None:
    assert placeholder_message("agent_tools", allowed=False) == (
        "agent_tools usa {source}, y el perfil no resuelve raíces del código: escribe las rutas "
        "tal cual"
    )
    assert placeholder_message("agent_tools", allowed=True) == (
        "agent_tools usa {source}, que solo se expande en las órdenes de los controles y de la "
        "aceptación, en paths (writable, protected, generated), en code_paths, en hints y en el "
        "texto de scoped_hints"
    )


# What the mutation found unsaid (0.38.2): each message whole, and the edges of the walk.


def test_a_table_without_members_names_none() -> None:
    assert workspace_table({}, WHERE) == WorkspaceTable(())
    assert workspace_table({"exclude": ["x"]}, WHERE) == WorkspaceTable((), ("x",))


def test_a_pattern_outside_the_project_is_told_where_it_was_written() -> None:
    with pytest.raises(ConfigError) as refused:
        workspace_table({"members": ["../other"]}, WHERE)

    assert str(refused.value) == (
        f"{WHERE}.members: '../other' sale del proyecto, y Lictor solo verifica lo que hay en él"
    )


def test_the_project_owns_its_root_and_each_member_its_own() -> None:
    project = WorkspaceRoot(file="pyproject.toml", root="src", is_project=True, has_src=True)

    sources = _resolve(("cli",), [_member("cli")], project=project)

    assert sources.roots == (Root("src", PROJECT_OWNER), Root("cli/src", "cli"))


def test_each_refusal_of_the_workspace_reads_whole() -> None:
    nested = Candidate(path="cli", has_file=True, has_src=True, has_workspace=True)
    build = Candidate(path="build", has_file=False, has_files=True)
    refused = []
    for members, candidates in (
        (("cli",), [nested]),
        (("*",), [build]),
        (("*",), [_member("mi cli")]),
        (("docs",), [_member("docs", src=False)]),
    ):
        with pytest.raises(ConfigError) as error:
            _resolve(members, candidates)
        refused.append(str(error.value))

    assert refused == [
        "cli declara un workspace propio dentro del de pyproject.toml, y los workspaces anidados "
        "no se admiten: quita su tabla, o sácalo de members",
        "build casa con members de pyproject.toml y tiene ficheros, pero no pyproject.toml: el "
        "gestor del workspace lo rechaza. Añádele uno, o sácalo con exclude",
        "La raíz 'mi cli/src' del workspace de pyproject.toml tiene caracteres que Lictor no puede "
        "escribir sin comillas en una orden: usa solo letras, cifras, '.', '_', '-' y '/'",
        "Ningún miembro del workspace de pyproject.toml tiene código en src/, así que no hay nada "
        "que verificar: confirma el primer fichero del paquete de un miembro "
        "(<miembro>/src/<paquete>/__init__.py)",
    ]


def test_a_workspace_file_in_a_folder_is_named_by_its_file_alone() -> None:
    deep = WorkspaceRoot(file="a/b/pyproject.toml", root="src", is_project=False, has_src=False)
    build = Candidate(path="build", has_file=False, has_files=True)

    with pytest.raises(ConfigError, match=r"tiene ficheros, pero no pyproject\.toml: el gestor"):
        _resolve(("*",), [build], project=deep)


def test_a_hidden_folder_is_told_by_its_last_name() -> None:
    hidden = Candidate(path="packages/x/.cache", has_file=False, has_files=True)

    sources = _resolve(("packages/*/*",), [hidden, _member("packages/x/a")])

    assert sources.paths == ("packages/x/a/src",)


def test_a_path_without_the_placeholder_stays_even_without_roots() -> None:
    assert expand_paths(["tests", "{source}/x"], []) == ["tests"]


@pytest.mark.parametrize("root_requires", [["requests", "encina-cli"], ["encina-cli", "requests"]])
def test_a_requirement_that_is_no_member_is_passed_over(root_requires: list[str]) -> None:
    members = (Member("cli", "encina-cli"),)

    assert unreached_members(root_requires, members) == ()


def test_two_roots_with_one_module_are_told_whole() -> None:
    facts = _facts(modules={"cli/src": (TopModule("acme"),), "portal/src": (TopModule("acme"),)})

    assert sources_check(facts)[2] == (
        "acme está en varias raíces (cli/src, portal/src): en el path, la primera esconde a las "
        "demás. Cambia el nombre de uno, o hazlo un paquete de espacio de nombres (sin "
        "__init__.py) en todas",
    )


def test_a_project_root_without_src_is_warned_of_whole() -> None:
    sources = Sources(roots=(Root("cli/src", "cli"),), without_root=(PROJECT_OWNER,))

    _, warnings, _ = sources_check(SourcesFacts(sources, {}))

    assert warnings == (
        "La raíz es un proyecto sin código en src/: no tiene raíz hasta que lo tenga.",
    )


@pytest.mark.timeout(10)
def test_a_cycle_of_members_ends_and_reaches_both() -> None:
    """Each member is followed once: two members that require each other don't loop."""
    members = (
        Member("cli", "encina-cli", ("encina-portal",)),
        Member("portal", "encina-portal", ("encina-cli>=1",)),
        Member("docs", "encina-docs"),
    )

    assert unreached_members(("encina-cli",), members) == ("docs",)
