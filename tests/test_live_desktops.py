"""Windows desktops by voice: understood here, and checked."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from test_live_numbers import live

from glider.live import desktops
from glider.live.agent import EAR_DID
from glider.live.desktops import Ask, command, line, steps


@pytest.mark.parametrize(
    "said, to",
    [
        ("Switch desktop.", "switch"), ("Swit desktop", "switch"), ("Switch the desktop", "switch"), ("change desktops", "switch"),
        ("go to the other desktop", "switch"), ("go to another desktop", "switch"), ("next desktop", "next"),
        ("go to the right desktop", "next"), ("Move to the left desktop.", "previous"),
        ("go back to the previous desktop", "previous"), ("go to desktop two", 2), ("Desktop 3", 3),
        ("switch to the second desktop please", 2), ("switch to desktop number one", 1),
    ],
)  # fmt: skip
def test_a_desktop_is_asked_for_in_many_ways(said, to):
    assert command(said) == Ask(to)


def test_other_words_are_no_desktop_switch():
    for said in ("show desktop", "go to desktop", "desktop", "switch tab", "open the file on my desktop",
                 "click the desktop icon", "next tab", "switch"):  # fmt: skip
        assert command(said) is None, said
    assert line("desktop next") == Ask("next") and line("desktop 2") == Ask(2)
    assert line("press ctrl+tab") is None and line('click @"desktop 2"') is None


def test_how_far_to_go():
    assert steps(Ask("next"), (2, 3)) == 1 and steps(Ask("previous"), (2, 3)) == -1
    assert steps(Ask("switch"), (2, 3)) == 1 and steps(Ask("switch"), (3, 3)) == -1
    assert steps(Ask(1), (3, 3)) == -2 and steps(Ask(2), (2, 3)) == 0
    assert steps(Ask("next"), None) == 1  # an older Windows: try
    assert "last" in steps(Ask("next"), (3, 3)) and "first" in steps(Ask("previous"), (1, 3))
    assert "only 3" in steps(Ask(5), (1, 3)) and "only one" in steps(Ask("switch"), (1, 1))


def screens(monkeypatch, s, at, stuck=False):
    """Three desktops that follow the keys pressed."""
    now = [at]
    act = s.live_act

    async def press(lines, **kw):
        if not stuck and "win+ctrl+" in lines[0]:
            now[0] += 1 if lines[0].endswith("right") else -1
        return await act(lines, **kw)

    s.live_act, s.platform = press, "windows"
    monkeypatch.setattr(desktops, "where", lambda: (now[0], 3))
    monkeypatch.setattr("glider.live.agent.DESKTOP_STEP_S", 0)
    return now


def test_switch_desktop_is_done_here_once(monkeypatch):
    async def check(s, agent):
        now = screens(monkeypatch, s, 2)
        agent.ear = SimpleNamespace(started_t=s.clock.now())
        await agent._heard_here("Switch desktop.", s.clock.now())
        assert now == [3] and s.ran == ["press win+ctrl+right"]
        # The model hears it too, and may call anything for it.
        for late in ("press ctrl+tab", "desktop switch", "press win+ctrl+right"):
            assert (await agent.tool_act([late]))["note"] == EAR_DID
        assert now == [3] and len(s.ran) == 1
        await agent._heard_here("go to desktop one", s.clock.now())
        assert now == [1] and len(s.ran) == 3
        await agent._heard_here("previous desktop", s.clock.now())
        assert now == [1] and "Desktop 1 is the first one" in s.told[-1]

    live(check)


def test_the_model_can_switch_it_and_hears_when_it_did_not(monkeypatch):
    async def check(s, agent):
        now = screens(monkeypatch, s, 1)
        out = await agent.tool_act(["desktop next"])
        assert out["ok"] and now == [2] and "on desktop 2 of 3" in out["done"][0]
        t = s.clock.now()
        await agent._heard_here("next desktop", t - 1)  # heard here after the model did it
        assert now == [2]

    live(check)

    async def stuck(s, agent):
        monkeypatch.setattr("glider.live.agent.DESKTOP_LOOKS", 1)
        screens(monkeypatch, s, 1, stuck=True)
        out = await agent.tool_act(["desktop next"])
        assert not out["ok"] and "still on desktop 1" in out["error"]

    live(stuck)


def test_the_registry_is_read_as_windows_writes_it(monkeypatch):
    import sys

    ids = [bytes([i]) * 16 for i in (7, 8, 9)]
    values = {"VirtualDesktopIDs": b"".join(ids), "CurrentVirtualDesktop": ids[1]}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *a): ...

    fake = SimpleNamespace(
        HKEY_CURRENT_USER=1, OpenKey=lambda *a: Key(), QueryValueEx=lambda k, name: (values[name], 3)
    )
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(sys, "platform", "win32")
    assert desktops.where() == (2, 3)
    values["CurrentVirtualDesktop"] = b"x" * 16
    assert desktops.where() is None


def test_no_desktops_off_windows():
    async def check(s, agent):
        s.platform = "macos"
        await agent._heard_here("switch desktop", s.clock.now())
        assert not s.ran

    live(check)


def test_desktop_two_is_understood_as_it_is_heard():
    for said in ("Move to desktop too.", "to desktop tool.", "to desktop 2"):
        assert command(said) == Ask(2), said
    for said in ("my desktop too", "desktop too", "desktop tool", "I use the desktop too", "to desktop"):
        assert command(said) is None, said


def test_ways_to_ask_for_the_start_menu():
    for said in ("Windows button", "Click Windows step button.", "click the Windows button", "press the Windows key",
                 "open the start menu please"):  # fmt: skip
        assert command(said) == Ask("start"), said
    for said in ("click Windows", "windows", "start", "click the start button", "close the window", "menu"):
        assert command(said) is None, said
    for by_model in ('click @"Windows button"', "press win", "desktop start"):
        assert line(by_model) == Ask("start"), by_model
    assert line("press win+r") is None and line('click @"Start button"') is None


def test_the_start_menu_is_opened_once(monkeypatch):
    async def check(s, agent):
        screens(monkeypatch, s, 2)
        agent.ear = SimpleNamespace(started_t=s.clock.now())
        await agent._heard_here("Windows button", s.clock.now())
        assert s.ran == ["press win"]
        for late in ('click @"Windows button"', "press win"):  # again would close it
            assert (await agent.tool_act([late]))["note"] == EAR_DID
        assert len(s.ran) == 1

    live(check)

    async def by_model(s, agent):
        screens(monkeypatch, s, 2)
        began = s.clock.now() - 1
        assert (await agent.tool_act(['click @"Windows button"']))["ok"]
        await agent._heard_here("Windows button", began)
        assert s.ran == ["press win"]

    live(by_model)
