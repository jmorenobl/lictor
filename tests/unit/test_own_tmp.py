"""The `TMPDIR` of each run of the red's impostors with `acceptance.parallel` (0.38.2, D4, D5)."""

import os
import tempfile
from pathlib import Path

import pytest

from lictor.application import run_files
from lictor.application.run_files import (
    OWN_TMP_PREFIX,
    TEMP_NAME_CHARS,
    _own_tmp_root,
    _scratch_root,
    own_tmp_dir,
    own_tmp_root,
    scratch_roots,
    sweep_scratch,
)
from lictor.domain.errors import EnvironmentUnavailableError


def _temp_of_length(base: Path, length: int) -> Path:
    """A directory whose path has exactly `length` characters, under `base`."""
    pad = length - len(str(base)) - 1
    assert pad > 0, "la base es demasiado larga para la prueba"
    path = base / ("d" * pad)
    path.mkdir(parents=True, exist_ok=True)
    assert len(str(path)) == length
    return path


@pytest.fixture
def short(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The shorter root, a directory of the test's own in place of `/tmp`."""
    path = tmp_path / "s"
    path.mkdir()
    monkeypatch.setattr(run_files, "SHORT_TMP", path)
    return path


def _own_length(short: Path, project: Path) -> int:
    """How long an own `TMPDIR` under the shorter root would be."""
    root = short / _scratch_root(project).name
    return len(str(root)) + len("/") + len(OWN_TMP_PREFIX) + TEMP_NAME_CHARS


def _with_temp(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(path))


def test_the_shorter_root_when_an_own_tmpdir_there_is_no_longer_than_serial(
    tmp_path: Path, short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS: the user's temporary directory is long; under `/tmp` the own one is shorter."""
    project = tmp_path / "p"
    _with_temp(monkeypatch, _temp_of_length(tmp_path / "long", _own_length(short, project) + 15))

    assert _own_tmp_root(project) == short / _scratch_root(project).name
    assert own_tmp_root(project) == short / _scratch_root(project).name


def test_exactly_as_long_as_serial_is_still_the_shorter_root(
    tmp_path: Path, short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "p"
    _with_temp(monkeypatch, _temp_of_length(tmp_path / "eq", _own_length(short, project)))

    assert _own_tmp_root(project).parent == short


def test_between_the_two_the_root_stays_where_the_person_chose(
    tmp_path: Path, short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Longer than `/tmp` and shorter than an own `TMPDIR` there: moving it would not shorten
    anything, and would leave the person's file system (C3)."""
    project = tmp_path / "p"
    between = len(str(short)) + 5
    assert between < _own_length(short, project)
    base = tmp_path / "b"
    pad = max(between - len(str(base)) - 1, 1)
    chosen = base / ("d" * pad)
    chosen.mkdir(parents=True)
    _with_temp(monkeypatch, chosen)
    assert len(str(short)) < len(str(chosen)) < _own_length(short, project)

    assert _own_tmp_root(project) == _scratch_root(project)
    assert own_tmp_root(project) is None


def test_a_short_temporary_directory_keeps_the_usual_root(
    tmp_path: Path, short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linux with `/tmp`: the root of always."""
    project = tmp_path / "p"
    _with_temp(monkeypatch, short)

    assert _own_tmp_root(project) == _scratch_root(project)


def test_without_the_shorter_root_on_disk_the_usual_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_files, "SHORT_TMP", tmp_path / "no-existe")
    project = tmp_path / "p"
    _with_temp(monkeypatch, _temp_of_length(tmp_path / "long", 200))

    assert _own_tmp_root(project) == _scratch_root(project)


@pytest.fixture
def mac_like(tmp_path: Path, short: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    project = tmp_path / "p"
    project.mkdir()
    _with_temp(monkeypatch, _temp_of_length(tmp_path / "long", _own_length(short, project) + 20))
    return project


def test_an_own_tmpdir_is_private_empty_and_gone_after(mac_like: Path, short: Path) -> None:
    with own_tmp_dir(mac_like) as tmp:
        assert tmp.parent.parent == short
        assert tmp.name.startswith(OWN_TMP_PREFIX)
        assert len(tmp.name) == len(OWN_TMP_PREFIX) + TEMP_NAME_CHARS
        assert list(tmp.iterdir()) == []
        assert os.lstat(tmp.parent).st_mode & 0o777 == 0o700
        assert len(str(tmp)) <= len(tempfile.gettempdir())
    assert not tmp.exists()


def test_two_runs_never_share_their_tmpdir(mac_like: Path) -> None:
    with own_tmp_dir(mac_like) as one, own_tmp_dir(mac_like) as other:
        assert one != other


def test_the_shorter_root_is_swept_and_named_for_signatures(mac_like: Path, short: Path) -> None:
    root = short / _scratch_root(mac_like).name
    with own_tmp_dir(mac_like) as tmp:
        assert str(tmp.parent) in scratch_roots(mac_like)
        assert str(_scratch_root(mac_like)) in scratch_roots(mac_like)
        (tmp / "dejado").write_text("x", encoding="utf-8")
    root.mkdir(exist_ok=True)
    (root / "huerfano").mkdir()

    sweep_scratch(mac_like)

    assert not root.exists()


def test_one_root_is_named_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "p"
    _with_temp(monkeypatch, tmp_path)
    monkeypatch.setattr(run_files, "SHORT_TMP", tmp_path)

    roots = scratch_roots(project)

    assert len(roots) == len(set(roots))
    assert roots.count(str(_scratch_root(project))) == 1


def test_a_shorter_root_someone_else_could_write_into_is_refused_with_its_remedy(
    mac_like: Path, short: Path
) -> None:
    """Moving `TMPDIR` changes nothing for it: the remedy is to go back to one at a time."""
    root = short / _scratch_root(mac_like).name
    root.mkdir()
    root.chmod(0o777)

    with pytest.raises(EnvironmentUnavailableError) as err, own_tmp_dir(mac_like):
        pass

    assert str(root) in err.value.message
    assert "deja acceptance.parallel en 1" in err.value.message
    assert "apunta TMPDIR" not in err.value.message


def test_the_usual_root_keeps_its_remedy(
    tmp_path: Path, short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "p"
    _with_temp(monkeypatch, short)
    root = _scratch_root(project)
    root.mkdir()
    root.chmod(0o777)

    with pytest.raises(EnvironmentUnavailableError) as err, own_tmp_dir(project):
        pass

    assert "apunta TMPDIR a un directorio solo tuyo y vuelve a lanzar" in err.value.message
