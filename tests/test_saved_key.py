"""The Gemini key saved in the Windows tray's Settings (clients/windows
saved_key.rs): saving it is the user's choice of Google, so the brain the tray
starts plans and hears with Gemini, unless the user named another service. A
key that is only in the environment still picks nothing (public #1250)."""

import os
import re
from pathlib import Path

import pytest

from glider import cli
from glider import config as config_mod
from glider import server as server_mod
from glider.config import Config, split_spec
from glider.first_model import unsafe
from glider.safety.egress import SAVED_KEY_ENV, SAVED_KEY_MODELS

RUST = (Path(__file__).resolve().parents[1] / "clients/windows/src/saved_key.rs").read_text(encoding="utf-8")
PLANNER, STT = SAVED_KEY_MODELS["gemini"]


@pytest.fixture
def env(monkeypatch, tmp_path):
    """The environment of a brain the tray started with a saved key."""
    for name in list(os.environ):
        if name.startswith("GLIDER_") or name.endswith("_API_KEY"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [tmp_path / "none.toml"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv(SAVED_KEY_ENV, "gemini")
    return monkeypatch


def brain(env, *argv):
    """The Config the tray's brain would listen with (it is not started)."""
    seen = {}

    async def fake_serve(host, port, cfg):
        seen["cfg"] = cfg

    env.setattr(server_mod, "serve", fake_serve)
    args = cli.build_parser().parse_args(["serve", "--only-named-hosted", *argv])
    assert args.func(args) in (None, 0)
    return seen["cfg"]


def test_the_saved_key_covers_typing_push_to_talk_and_live(env, capsys):
    cfg = brain(env)
    assert (cfg.provider, cfg.stt, cfg.decider) == (PLANNER, STT, "local")
    for spec in (cfg.provider, cfg.stt):
        assert cli._vendor_has_key(cfg, spec)
    assert split_spec(cfg.live_provider)[0] == "gemini-live" and cfg.api_key("gemini")
    out = capsys.readouterr().out
    assert f"using the key saved in Glider's Settings: planner {PLANNER}, speech-to-text {STT}" in out
    assert f"model {PLANNER} uses GEMINI_API_KEY, saved in Glider's Settings" in out
    assert "not-a-real-key" not in out


def test_a_key_only_in_the_environment_picks_no_company(env):
    env.delenv(SAVED_KEY_ENV)
    cfg = brain(env)
    assert (cfg.provider, cfg.stt) == (Config().provider, "off")


def test_an_unknown_company_changes_nothing(env):
    env.setenv(SAVED_KEY_ENV, "example")
    assert brain(env).provider == Config().provider


def test_what_the_user_named_wins(env, tmp_path):
    env.setenv("GLIDER_PROVIDER", "anthropic:claude-haiku-5-5")
    cfg = brain(env)
    # The voice does not go to Google when the user picked another planner.
    assert (cfg.provider, cfg.stt) == ("anthropic:claude-haiku-5-5", "off")
    env.setenv("GLIDER_PROVIDER", "ollama:qwen3-vl:4b-instruct")
    cfg = brain(env)
    assert (cfg.provider, cfg.stt, cfg.decider) == ("ollama:qwen3-vl:4b-instruct", "off", "local")
    env.delenv("GLIDER_PROVIDER")
    path = tmp_path / "config.toml"
    path.write_text('stt = "off"\n')
    env.setattr(config_mod, "CONFIG_PATHS", [path])
    cfg = brain(env)
    assert (cfg.provider, cfg.stt) == (PLANNER, "off")


def test_a_gemini_planner_the_user_named_still_gets_push_to_talk(env):
    env.setenv("GLIDER_PROVIDER", "gemini:gemini-4-argon")
    cfg = brain(env)
    assert (cfg.provider, cfg.stt) == ("gemini:gemini-4-argon", STT)


def test_the_planner_failed_no_safety_check(env):
    assert not unsafe(split_spec(PLANNER)[1])


def test_the_tray_and_the_brain_use_the_same_names():
    names = dict(re.findall(r'const (\w+): &str = "([^"]+)";', RUST))
    assert names["SAVED_ENV"] == SAVED_KEY_ENV
    assert names["VENDOR"] in SAVED_KEY_MODELS
    assert names["KEY_ENV"] == cli.KEY_ENV_FOR[names["VENDOR"]]
