"""The skill `lictor-bootstrap`: its size, and that what it teaches is what the engine takes.

Every JSON block it shows is a piece of `lictor.json` that loads with the real loader, over what
`lictor init` writes for the profile; and what it quotes of `doctor` is what `doctor` says.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from lictor.adapters.config.loader import DEFAULT_PROFILES_DIR, PackagedProfiles, load_config
from lictor.application.skill import (
    END_LINE,
    PROFILE_SLOT,
    ProjectProfile,
    parse_profile_skill,
    profile_part,
    render_skill,
    skill_body,
    skill_part,
    skill_spec,
    skill_stub,
)
from lictor.domain.base_proof import (
    PieceResult,
    Uncovered,
    WithdrawGroup,
    base_detail,
    base_problems,
    base_warnings,
)
from lictor.domain.entry_points import FORMS, EntryPoint, EntryTarget
from lictor.domain.entry_start import Seen, entry_start_problems

SPEC = skill_spec("bootstrap")
ROOT = Path("/proyecto")
PROFILES = ("generic", "python-uv")
# An agent asks for a part with a command: well under the 30,000 characters a command's output is
# shown whole with, and short enough to read at its step and no other.
PART_CHARS = 6000
# The skill whole, with a profile: about 5,000 tokens at 2.4 characters each, what Claude Code
# keeps of a skill when it compacts a conversation.
WHOLE_CHARS = 12000

_JSON = re.compile(r"^```json\n(?P<code>.*?)^```$", re.M | re.S)
_PART = re.compile(r"`lictor skill --show --name bootstrap --part (\w+)`")
_MODEL = dict.fromkeys(("driver", "implement", "refactor"), "claude-sonnet-5-5")
# What `lictor init` leaves for the person to write under a profile that knows no toolchain.
_LEFT_TO_WRITE: dict[str, dict[str, Any]] = {
    "python-uv": {},
    "generic": {
        "paths": {
            "writable": ["pedidos/"],
            "driver": ["acceptance/"],
            "protected": ["features/", "acceptance/"],
        },
        "code_paths": ["pedidos/"],
        "acceptance": {"run": "prueba {out}", "failure_exit_codes": [1]},
        "agent_tools": ["Bash(prueba:*)"],
    },
}


def _profile_text(profile: str) -> str:
    return PackagedProfiles().profile_text(profile, "bootstrap") or ""


def _whole(profile: str) -> str:
    project = ProjectProfile(root=ROOT, cwd=ROOT, declared=profile)
    part = profile_part(project, PackagedProfiles(), SPEC)
    return render_skill("0", SPEC, skill_body(SPEC), part)


def _blocks() -> list[tuple[str, str, str]]:
    """Each JSON block: where it is, the profile it is loaded with and its text. One of the
    parts, which name no toolchain, has to load with every profile."""
    texts = [(part, profile, skill_part(SPEC, part)) for part in SPEC.parts for profile in PROFILES]
    texts += [(f"{profile}.bootstrap", profile, _profile_text(profile)) for profile in PROFILES]
    return [(where, profile, m["code"]) for where, profile, t in texts for m in _JSON.finditer(t)]


@pytest.mark.parametrize(("where", "profile", "code"), _blocks())
def test_each_configuration_it_shows_loads(
    tmp_path: Path, where: str, profile: str, code: str
) -> None:
    version = json.loads((DEFAULT_PROFILES_DIR / f"{profile}.json").read_text("utf-8"))["version"]
    shown = json.loads(code)
    written = {
        "version": "0.1",
        "profile": f"{profile}@{version}",
        "backend": {"model": _MODEL},
        "hints": "x",
        **_LEFT_TO_WRITE[profile],
        **shown,
    }
    (tmp_path / "src" / "pedidos").mkdir(parents=True)
    (tmp_path / "lictor.json").write_text(json.dumps(written), encoding="utf-8")

    config = load_config(tmp_path)

    assert [s.id for s in config.services] == [s["id"] for s in shown["services"]], where
    assert [p.id for p in config.entry_points] == [p["id"] for p in shown.get("entry_points", [])]
    assert (config.base is None) == ("base" not in shown)


def test_the_configurations_are_there_to_be_loaded() -> None:
    shown = {where for where, _, _ in _blocks()}

    assert shown == {"entradas", "piezas", "generic.bootstrap", "python-uv.bootstrap"}


def test_each_part_is_asked_for_in_the_body_once_and_in_order() -> None:
    assert tuple(_PART.findall(skill_body(SPEC))) == SPEC.parts


@pytest.mark.parametrize("part", SPEC.parts)
def test_a_part_is_short_and_closed(part: str) -> None:
    text = skill_part(SPEC, part)

    assert len(text) <= PART_CHARS
    assert text.startswith("# ")
    assert text.endswith(f"\n\n{END_LINE}\n")


@pytest.mark.parametrize("profile", PROFILES)
def test_the_whole_skill_survives_a_compaction(profile: str) -> None:
    text = _whole(profile)

    assert len(text) <= WHOLE_CHARS
    assert text.startswith("# Skill de Lictor para los cimientos de un proyecto (Lictor 0)\n")
    assert "`lictor skill --show --name bootstrap`, con el mismo `--profile`" in text
    assert "<!--" not in text


def test_every_profile_brings_its_part() -> None:
    assert tuple(PackagedProfiles().names()) == PROFILES
    assert skill_body(SPEC).count(PROFILE_SLOT) == 1
    for profile in PROFILES:
        parse_profile_skill(profile, _profile_text(profile))


def test_the_stub_loads_the_skill_and_tells_the_two_apart() -> None:
    stub = skill_stub(SPEC)
    description = stub.split("---", 2)[1]

    assert stub.startswith("---\nname: lictor-bootstrap\n")
    assert "\n!`lictor skill --show --name bootstrap 2>&1 || true`\n" in stub
    assert "\nallowed-tools: Bash(lictor skill --show *)\n" in stub
    assert "0.39.0" in stub
    assert "usa la skill `lictor`" in description
    assert len(description) < 1024  # what the Agent Skills standard admits


@pytest.mark.parametrize(
    "rule",
    [
        "**Escribes base, nunca comportamiento.**",
        "**Enseña cada fichero antes de escribirlo**",
        "No hagas commits ni lances `lictor run` o `lictor register`",
        "No relajes nada para que algo pase",
        "No instales skills, plugins ni servidores de terceros",
        "**Pregunta de una en una**",
        "**no congela la deuda**",
    ],
)
def test_the_body_states_its_limits(rule: str) -> None:
    assert rule in skill_body(SPEC)


def test_it_names_every_form_of_an_entry_point() -> None:
    text = skill_part(SPEC, "entradas")

    for form in FORMS:
        assert f"`{form}`" in text


def _quoted(part: str, title: str) -> list[str]:
    """What the first column of the table under `title` quotes, without its `…`."""
    section = skill_part(SPEC, part).split(title)[1]
    return [text.removesuffix(" …") for text in re.findall(r"^\| [✓✗⚠ ]*«(.+?)»", section, re.M)]


def test_what_it_quotes_of_the_entry_points_is_what_doctor_says() -> None:
    point = EntryPoint("cli", "cli", EntryTarget("a", "b"), (), (), "")
    states = ("sin_nombre", "sin_cargar", "fija", "envuelta")
    said = [entry_start_problems(Seen({}, {"cli": state}), [point])[0] for state in states]

    quoted = _quoted("entradas", "## Lo que Lictor exige")

    assert len(quoted) == len(said)
    for quote, text in zip(quoted, said, strict=True):
        assert quote in text


def test_what_it_quotes_of_the_base_is_what_doctor_says() -> None:
    shared = WithdrawGroup(("a", "b"), ("X",), ("X",))
    said = [
        base_detail([PieceResult("a", "demostrado", ("c",))], [Uncovered("b", "x")], 1, 0),
        *base_problems([PieceResult("a", o) for o in ("pasa_sin", "se_salta", "sin_usar")], []),
        *base_warnings([PieceResult("a", "no_retirable")], [shared]),
        *base_warnings([PieceResult("a", "no_dijo_nada")], []),
    ]

    quoted = _quoted("base", "## Lo que dice `lictor doctor`")

    assert len(quoted) == len(said)
    for quote, text in zip(quoted, said, strict=True):
        assert quote in text
