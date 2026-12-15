"""The guide to writing a project's rules and its condensed copy in the skill stay in step.

`docs/writing-rules.md` is the canonical page; the skill carries each rule's title and its check.
Sections 1, 2 and 4 of the page were frozen for experiment A1 by their hash: a change there has to
be deliberate, and announced to A1, never silent.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GUIDE = REPO_ROOT / "docs" / "writing-rules.md"
SKILL_BODY = REPO_ROOT / "src" / "lictor" / "skill" / "body.md"

FROZEN_SHA256 = "27058990c532ca722e48f118951b6ae2d9f82343e82da9c25d121f9f8ecf00da"
TITLE = "# Cómo escribir las reglas del proyecto para Lictor"

_GUIDE_RULE = re.compile(
    r"^### (G\d) · ([^\n]+)\n.*?^\*Cómo saber si se cumple:\* ([^\n]+)$",
    re.MULTILINE | re.DOTALL,
)
_SKILL_RULE = re.compile(
    r"^\s*- \*\*(G\d) · ([^*]+)\.\*\* Se cumple si: (.+?)(?=\n\s*-|\n\n)", re.M | re.S
)


def _frozen_extract(text: str) -> str:
    start = text.index(TITLE)
    section_3 = text.index("\n## 3.", start) + 1
    section_4 = text.index("## 4.", section_3)
    section_5 = text.index("\n## 5.", section_4) + 1
    head = text[start:section_3].rstrip("\n")
    tail = text[section_4:section_5].rstrip("\n")
    return f"{head}\n\n{tail}\n"


def _squash(text: str) -> str:
    return " ".join(text.split())


def _guide_rules() -> dict[str, tuple[str, str]]:
    text = GUIDE.read_text(encoding="utf-8")
    return {m[1]: (m[2], _squash(m[3])) for m in _GUIDE_RULE.finditer(text)}


def _skill_rules() -> dict[str, tuple[str, str]]:
    text = SKILL_BODY.read_text(encoding="utf-8")
    return {m[1]: (_squash(m[2]), _squash(m[3])) for m in _SKILL_RULE.finditer(text)}


def test_frozen_sections_keep_their_hash() -> None:
    extract = _frozen_extract(GUIDE.read_text(encoding="utf-8"))

    digest = hashlib.sha256(extract.encode("utf-8")).hexdigest()

    assert digest == FROZEN_SHA256, (
        "Las secciones 1, 2 y 4 de docs/writing-rules.md cambiaron y están congeladas para A1: "
        "un cambio ahí se avisa a A1 y se actualiza este hash a la vez."
    )


def test_guide_has_the_nine_rules() -> None:
    assert sorted(_guide_rules()) == [f"G{n}" for n in range(1, 10)]


def test_skill_carries_each_rule_title_literally() -> None:
    guide = {rule: title for rule, (title, _) in _guide_rules().items()}
    skill = {rule: title for rule, (title, _) in _skill_rules().items()}

    assert skill == guide


def test_skill_carries_each_rule_check_literally() -> None:
    guide = {rule: check for rule, (_, check) in _guide_rules().items()}
    skill = {rule: check for rule, (_, check) in _skill_rules().items()}

    assert skill == guide


def test_skill_links_the_guide_by_url() -> None:
    url = "https://github.com/jmorenobl/lictor/blob/master/docs/writing-rules.md"

    assert url in SKILL_BODY.read_text(encoding="utf-8")
