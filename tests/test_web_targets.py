"""Synthetic Windows accessibility snapshots. No external site, API or real input."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from glider import web_targets as web
from glider.commands import Rejected, parse_line
from glider.instant import InstantError
from glider.live.resolve import Resolver, match_ax
from glider.types import Frame
from brain_host import as_brain_host
from test_instant import NoNetwork, ack, client, send, until
from test_live_agent_refs import _session

FRAME = Frame(b"", 128, 96, 0, seq=17)


def feed(role="article", label="7 Likes. Like", first="2 Likes. Unlike"):
    rows = []

    def add(role, title, x, y, w, h, **kw):
        rows.append(dict(n=len(rows) + 1, role=role, title=title, x=x, y=y, w=w, h=h, **kw))

    add("field", "Address and search bar", 1, 1, 80, 8, value="https://x.com/home")
    add("button", "Like", 95, 1, 20, 8)  # toolbar
    add("document", "Home / X", 0, 10, 128, 86)
    for y, who, text, action in [(10, "@ann", "Invoice 240", first), (50, "@bob", "Invoice 24", label)]:
        add(role, "", 10, y, 100, 40)
        add("link", who, 14, y + 1, 30, 8)
        add("text", text, 14, y + 12, 65, 10)
        add("button", "Reply", 14, y + 26, 22, 10)
        add("button", action, 70, y + 26, 36, 10)
    return dict(table="control_42", frame=[128, 96], elements=rows)


def pick(text, reply=None, pointer=None):
    req = web.request(text)
    assert req is not None, text
    return web.Page(reply or feed(), FRAME).select(req, pointer)


@pytest.mark.parametrize(
    "text",
    [
        "Please like the second post on X.com.",
        "like 2nd tweet",
        "Like post number 2",
        "like @bob's post",
        "like the post by @bob",
        'like the post with "Invoice 24"',
        "click the Like button on the post about Invoice 24",
        "like the bottom post",
    ],
)
def test_second_post_by_position_author_or_exact_phrase(text):
    target = pick(text)
    assert target.line == "press #13" and target.point == (88, 81)
    assert not target.liked and list(target.table.elements) == [13]


def test_already_liked_or_missing_button_never_shifts_the_ordinal():
    assert pick("like the top post").liked
    assert pick("like this post", pointer=(25, 61)).number == 13
    for title in ("3 Likes. Liked", "Unlike", "Undo like"):
        assert pick("like the second post", feed(label=title)).liked
    reply = feed()
    reply["elements"][7]["enabled"] = False
    with pytest.raises(InstantError):
        pick("like the first post", reply)
    reply["elements"].pop(7)
    assert pick("like the second post", reply).number == 13
    with pytest.raises(InstantError):
        pick("like the first post", reply)


@pytest.mark.parametrize(
    "text",
    [
        "like a post",
        "like this post",
        "like it",
        "like the post by @bo",
        "like the post about Invoice",
        "like the third post",
        "like the first post and then scroll",
    ],
)
def test_ambiguous_missing_or_unsupported_posts_stop(text):
    with pytest.raises(InstantError):
        pick(text)


@pytest.mark.parametrize(
    "why", ["disabled", "unbound", "moved", "mismatch", "ambiguous", "unidentified", "mention", "metric"]
)
def test_unsafe_matches_stop(why):
    data = feed()
    rows = data["elements"]
    if why == "disabled":
        rows[-1]["enabled"] = False
    if why == "unbound":
        del data["table"]
    if why == "moved":
        rows[-1]["y"] = 5
    if why == "mismatch":
        rows[0]["value"] = "https://x.com.example.org/"
    if why == "ambiguous":
        rows[-2]["title"] = "Like"
    if why == "unidentified":
        rows[8]["role"] = "group"
    if why == "mention":
        rows[9]["y"] = 75
    if why == "metric":
        rows[-1]["title"] = "500 Likes"
    with pytest.raises(InstantError):
        pick("like the post by @bob on x.com", data)


def test_other_websites_choose_visible_row_before_button_or_link():
    for role in ["row", "article", "cell"]:
        reply = feed(role, "Download", "Download")
        reply["elements"][0]["value"] = "https://billing.example.org"
        assert pick("Click Download next to Invoice 24", reply).number == 13
        assert pick("Click the Download button for the second item", reply).number == 13
        with pytest.raises(InstantError):
            pick("click Download button", reply)
        reply["elements"][-1]["role"] = "link"
        assert pick("Click Download link for Invoice 24", reply).number == 13
        with pytest.raises(InstantError):
            pick("click Download button for Invoice 24", reply)
    reply = feed("row", "Add to cart", "Add to cart")
    assert pick("Click Add to cart on the second row", reply).point == (88, 81)
    reply["elements"][-1]["title"] = "Save as"
    with pytest.raises(InstantError):
        pick("click Save button", reply)


def test_simple_click_needs_exact_label_and_a_unique_match():
    reply = feed("row", "Save", "Save as")
    assert pick("click Save", reply).number == 13
    with pytest.raises(InstantError):
        pick("Click Download", feed("row", "Download", "Download"))
    assert web.request("Click here") is None
    assert web.request("Right click Save") is None
    assert web.request("Press control+s") is None
    assert web.request("Click Save and then open the file") is None


def test_even_an_exact_author_cannot_select_a_nested_posts_button():
    reply = feed()
    reply["elements"].append(dict(n=14, role="article", x=60, y=70, w=50, h=18))
    with pytest.raises(InstantError):
        pick("like @bob's post", reply)


def test_planner_uses_a_native_press_and_rejects_ambiguous_repeated_controls():
    page = web.Page(feed("row", "Save", "Save as"), FRAME)
    cmd = page.ground(parse_line("click 80 80"))
    assert cmd.raw == "press #13" and cmd.args["table"] == "control_42"
    assert cmd.args["element"]["title"] == "Save"
    assert isinstance(page.ground(parse_line("click 80 80")), Rejected)
    page = web.Page(feed("row", "Save", "Save as"), FRAME)
    assert isinstance(page.ground(parse_line("click 22 80")), Rejected)
    for raw in ["click 80 80 right", "scroll 80 80 0 240", "click 1 1", "double 80 80"]:
        assert page.ground(parse_line(raw)).raw == raw
    assert isinstance(web.Page(feed(), FRAME).ground(parse_line("click 80 80")), Rejected)


def test_live_never_falls_back_to_the_top_match_or_a_pixel_guess():
    rows = feed("row", "Download", "Download")["elements"]
    assert match_ax("like button for @missing", feed()["elements"]) is None
    grounder = AsyncMock()
    resolver = Resolver(AsyncMock(return_value=rows), grounder, lambda: FRAME, chooser=AsyncMock())
    assert asyncio.run(resolver.find("Download", wait_s=0)) is None
    resolver.control_query = AsyncMock(side_effect=InstantError("ambiguous"))
    assert asyncio.run(resolver.find("like button on the second post", wait_s=0)) is None
    resolver.chooser.decide.assert_not_awaited()
    grounder.locate.assert_not_awaited()


def test_live_desktop_exact_button_survives_a_missing_web_document():
    async def run():
        s = _session()
        await s.live_start()
        try:
            agent = s.live
            agent.resolver.control_query = AsyncMock(side_effect=web.NoDocument("desktop"))
            agent.user_text = "click Search button"
            assert await agent._resolve_line('click @"Search button"') == ("click 1200 568", None)
            assert await agent._resolve_line("click @t1") == ("click 1200 568", None)
            agent.user_text = "click Search button for Invoice 24"
            assert (await agent._resolve_line("click @t1"))[1]
            assert (await agent._resolve_line("click 1200 568"))[1]
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_live_preserves_the_spoken_item_and_blocks_old_ref_pixels():
    async def run():
        s = _session()
        await s.live_start()
        try:
            agent = s.live
            agent.resolver.control_query = AsyncMock(side_effect=web.Page(feed(), FRAME).select)
            agent.user_text = "like the second post"
            resolved, error = await agent._resolve_line('click @"first Like button"')
            assert error is None and resolved.number == 13
            agent.user_text = ""
            again, error = await agent._resolve_line("click @t1")
            assert error is None and again is resolved
            assert (await agent._resolve_line("click 88 81"))[1]
            agent.user_text = "like the first post"
            assert (await agent._resolve_line("click @t1"))[1]
        finally:
            await s.live_stop()

    asyncio.run(run())


@pytest.mark.parametrize("case", ["browser", "form", "email", "desktop", "stale"])
def test_windows_browser_shortcut_needs_a_current_toolbar(case, monkeypatch):
    as_brain_host(monkeypatch, "windows")
    net = NoNetwork(monkeypatch)

    async def run():
        async with client("drive", decider="local") as (ws, s):
            s.platform = "windows"
            s.capabilities.update(["ax.query", "ax.search", "ax.controls"])
            fallback = s._plan_desktop = AsyncMock()
            reply = feed()
            if case == "form":
                reply["elements"][0]["y"] = 30
            if case == "email":
                reply["elements"][0]["title"] = "Email address"
            if case == "desktop":
                reply["elements"].pop(2)
            if case == "stale":
                reply["frame"] = [300, 300]
            await send(ws, "input.text.append", text="Open the find bar.", spoken=True)
            q = await until(ws, "ax.query")
            assert q["controls"] and q["terms"] == ["address"]
            await send(ws, "ax.result", query_id=q["query_id"], **reply)
            if case == "browser":
                c = (await until(ws, "computer.commands"))["cmds"][0]
                assert c["line"] == "press control+f"
                await ack(ws, c)
            await asyncio.wait_for(s.job, 3)
            assert fallback.await_count == int(case != "browser")
            assert len(s.acted) == int(case == "browser")
        assert not net.calls

    asyncio.run(run())


@pytest.mark.parametrize("case", ["success", "changed", "already", "unverified", "denied", "invoice", "ambiguous"])
def test_windows_drive_wire(case, monkeypatch):
    as_brain_host(monkeypatch, "windows")

    async def run():
        async with client("drive", decider="local") as (ws, s):
            s.platform = "windows"
            s.capabilities.update(["ax.query", "ax.search", "ax.controls"])
            text = "like the second post"
            reply = feed()
            if case == "invoice":
                text, reply = "Click Download for Invoice 24", feed("row", "Download", "Download")
            if case == "ambiguous":
                text = "like this post"
            if case == "already":
                reply = feed(label="2 Likes. Unlike")
            if case == "denied":
                text, reply = "Click Delete button for Invoice 24", feed("row", "Delete", "Delete")
            await send(ws, "input.text.append", text=text)
            q = await until(ws, "ax.query")
            assert q["controls"] is True
            await send(ws, "ax.result", query_id=q["query_id"], **reply)
            if case == "denied":
                ask = await until(ws, "confirm.request")
                await send(ws, "confirm.reply", confirm_id=ask["confirm_id"], approved=False)
            elif case not in ("already", "ambiguous"):
                c = (await until(ws, "computer.commands"))["cmds"][0]
                assert c["line"] == "press #13" and c["element"] == {"n": 13, "table": "control_42"}
                await ack(ws, c, ok=case != "changed", error="target_changed" if case == "changed" else None)
                if case in ("success", "unverified"):
                    for _ in range(1 if case == "success" else 2):
                        q = await until(ws, "ax.query")
                        after = feed(label="8 Likes. Unlike") if case == "success" else feed()
                        await send(ws, "ax.result", query_id=q["query_id"], **after)
            await asyncio.wait_for(s.job, 3)
            assert bool(s.stopped) == (case in ("changed", "unverified", "denied", "ambiguous"))
            assert len(s.acted) == int(case in ("success", "invoice", "unverified"))

    asyncio.run(run())
