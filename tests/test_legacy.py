"""Glider was called Freefall: old variables and folders keep working (glider.legacy)."""

from __future__ import annotations

from glider import legacy


def test_old_variables_are_read_under_the_new_name_unless_it_is_set():
    env = {
        "FREEFALL_PYTHON": "C:/py/python.exe",
        "FREEFALL_OWNER_TOKEN": "old",
        "GLIDER_OWNER_TOKEN": "new",
        "PATH": "x",
    }
    legacy.adopt_env(env)
    assert env["GLIDER_PYTHON"] == "C:/py/python.exe"
    assert env["GLIDER_OWNER_TOKEN"] == "new"
    assert env["FREEFALL_PYTHON"] == "C:/py/python.exe"  # left in place for older programs
    assert sorted(env) == ["FREEFALL_OWNER_TOKEN", "FREEFALL_PYTHON", "GLIDER_OWNER_TOKEN", "GLIDER_PYTHON", "PATH"]


def test_the_old_data_folder_moves_once_and_a_new_one_wins(tmp_path):
    (tmp_path / ".freefall" / "models").mkdir(parents=True)
    (tmp_path / ".freefall" / "client-consent.json").write_text("{}")
    d = legacy.data_home(tmp_path)
    assert d == tmp_path / ".glider"
    assert (d / "client-consent.json").read_text() == "{}"
    assert (d / "models").is_dir()
    assert not (tmp_path / ".freefall").exists()
    # Both exist: the new one is used and the old one left alone.
    (tmp_path / ".freefall").mkdir()
    assert legacy.data_home(tmp_path) == tmp_path / ".glider"
    assert (tmp_path / ".freefall").exists()


def test_the_old_config_folder_moves_with_its_config(tmp_path):
    (tmp_path / ".config" / "freefall").mkdir(parents=True)
    (tmp_path / ".config" / "freefall" / "config.toml").write_text('runs_dir = "C:/runs"\n')
    c = legacy.config_home(tmp_path)
    assert c == tmp_path / ".config" / "glider"
    assert (c / "config.toml").read_text() == 'runs_dir = "C:/runs"\n'


def test_nothing_old_means_the_new_names(tmp_path):
    assert legacy.data_home(tmp_path) == tmp_path / ".glider"
    assert legacy.config_home(tmp_path) == tmp_path / ".config" / "glider"
    assert not (tmp_path / ".glider").exists()  # resolving creates nothing


def test_a_failed_move_keeps_using_the_old_folder(tmp_path, monkeypatch):
    (tmp_path / ".freefall").mkdir()

    def refuse(self, target):
        raise PermissionError("in use")

    monkeypatch.setattr(type(tmp_path), "rename", refuse)
    assert legacy.data_home(tmp_path) == tmp_path / ".freefall"


def test_losing_a_race_to_move_uses_the_new_folder(tmp_path, monkeypatch):
    # The tray and its brain may both move it at once; the loser sees the new one.
    (tmp_path / ".freefall").mkdir()
    real = type(tmp_path).rename

    def other_got_there_first(self, target):
        real(self, target)
        raise FileNotFoundError("already moved")

    monkeypatch.setattr(type(tmp_path), "rename", other_got_there_first)
    assert legacy.data_home(tmp_path) == tmp_path / ".glider"
