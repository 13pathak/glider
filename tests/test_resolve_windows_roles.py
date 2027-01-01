"""Target lookup on Windows and Linux, whose clients name roles plainly
("button", "field") where the matcher's role sets use the macOS names."""

import asyncio

from glider.decide.base import Answer
from glider.live.resolve import Resolver, best_match, click_point, match_ax

# The kind of table Brave on x.com gives on Windows: browser tabs and
# toolbar first, then the page.
TOOLBAR = [dict(role="tab", title=f"Tab {i}", x=10 + 60 * i, y=5, w=50, h=20) for i in range(30)] + [
    dict(role="button", title=name, x=700 + 30 * i, y=40, w=24, h=24)
    for i, name in enumerate(
        [
            "Back",
            "Forward",
            "Reload",
            "Home",
            "Extensions",
            "Menu",
            "Bookmark",
            "Share",
            "Shields",
            "Rewards",
            "Wallet",
            "Sidebar",
        ]
    )
]
PAGE = [
    dict(role="field", label="Post text", x=600, y=200, w=500, h=60),
    dict(role="button", title="Post", x=1050, y=280, w=60, h=30),
    dict(role="link", title="Explore", x=100, y=300, w=80, h=20),
    dict(role="button", title="Reply", x=620, y=500, w=30, h=20),
    dict(role="button", title="Reply", x=620, y=700, w=30, h=20),
]
TABLE = TOOLBAR + PAGE


def test_role_words_match_windows_roles():
    assert match_ax("Post button", TABLE)[0]["title"] == "Post"
    assert match_ax("post text field", TABLE)[0]["label"] == "Post text"
    assert match_ax("Explore link", TABLE)[0]["title"] == "Explore"
    second = match_ax("second Reply button", TABLE)[0]
    assert second["title"] == "Reply" and second["y"] == 700


def test_the_choice_question_gets_the_closest_controls_not_the_first():
    seen = {}

    class Chooser:
        async def decide(self, questions, images=None):
            q = questions[0]
            seen["options"] = q.options
            pick = next(o for o in q.options if "'Post text'" in o)
            return [Answer(name=q.name, kind="choice", choice=pick, probabilities={pick: 0.9})]

    async def ax():
        return TABLE

    r = Resolver(ax, None, lambda: None, chooser=Chooser())
    # A loose description: no fast match, so the choice question decides.
    f = asyncio.run(r.find("compose area for posting", wait_s=0))
    assert f is not None and f.via == "ax+choice" and (f.x, f.y) == (850, 230)
    assert len(seen["options"]) == 41  # 40 controls and "none of these"
    assert any("'Post text'" in o for o in seen["options"])


def test_a_box_around_many_items_never_wins_over_the_item_itself():
    # Google Drive's file grid on Windows: a cell around the whole grid is
    # named after every item in it, so it matches as well as the folder does;
    # its centre is some other item (a file), clicked again and again.
    drive = [
        dict(role="button", title="10th Pre-Board", x=689, y=202, w=267, h=46),  # breadcrumb, another place
        dict(
            role="cell",
            title="4 things 10th Pre-Board Folder More info Notes Folder More info "
            "10th Pre-Board Date Sheet.pdf PDF More info Results.xlsx Sheet More info",
            x=346,
            y=379,
            w=1479,
            h=382,
        ),
        dict(role="cell", title="10th Pre-Board Folder More info", x=346, y=390, w=280, h=280),
        dict(role="cell", title="Notes Folder More info", x=640, y=390, w=280, h=280),
        dict(role="cell", title="10th Pre-Board Date Sheet.pdf PDF More info", x=934, y=390, w=280, h=280),
    ]
    c, _ = match_ax("10th pre-board folder", drive)
    assert c["title"].startswith("10th Pre-Board Folder"), c["title"]


def test_a_text_box_holding_a_link_is_clicked_at_its_end_not_on_the_link():
    # ChatGPT's message box after a pasted link: its centre was the link, so
    # every click opened the link's menu and typing went nowhere.
    box = dict(role="field", label="Work with ChatGPT", value="https://github.com/x/y", x=444, y=949, w=980, h=56)
    chip = dict(role="link", title="github.com/x/y", x=700, y=955, w=500, h=40)
    c, _ = match_ax("chat box", [box, chip])
    assert c is box
    x, y = click_point(box, [box, chip])
    assert (x, y) == (1400, 977) and not (700 <= x < 1200)


def test_a_number_box_is_found_as_a_box_and_clicked_off_its_arrows():
    # The clients list a number box as a field, without its value.
    box = dict(role="field", title="Quantity", x=400, y=300, w=60, h=24)
    offer = dict(role="button", title="Quantity discounts", x=400, y=360, w=160, h=30)
    for said in ("Quantity", "Quantity field", "the quantity box"):
        c, _ = match_ax(said, [offer, box])
        assert c is box, said
    x, _ = click_point(box, [offer, box])
    assert x == 430  # the arrows take the last 16 px or so


def test_an_empty_text_box_and_a_plain_button_keep_their_centre():
    empty = dict(role="field", label="Search", x=100, y=100, w=200, h=20)
    assert click_point(empty, [empty]) == (200, 110)
    button = dict(role="button", title="Post", x=1050, y=280, w=60, h=30)
    label = dict(role="text", title="Post", x=1060, y=285, w=40, h=20)
    assert click_point(button, [button, label]) == (1080, 295)


def test_a_control_over_the_centre_moves_the_click_to_a_free_spot():
    tile = dict(role="cell", title="Report.pdf", x=0, y=0, w=200, h=200)
    menu = dict(role="button", title="More actions", x=80, y=80, w=40, h=40)
    x, y = click_point(tile, [tile, menu])
    assert not (80 <= x < 120 and 80 <= y < 120) and 0 <= x < 200 and 0 <= y < 200


def test_search_hints_preserve_ordinals_and_read_fresh_positions():
    calls = []

    async def plain():
        return TABLE

    async def search(terms):
        calls.append(terms)
        return [dict(c, x=c["x"] + len(calls)) for c in TABLE]

    r = Resolver(plain, None, lambda: None, ax_search=search)
    for x in (636, 637):
        f = asyncio.run(r.find("the second Reply button", wait_s=0))
        assert f.via == "ax" and (f.x, f.y) == (x, 710)
    assert asyncio.run(r.find("first button", wait_s=0)).via == "ax"
    assert calls == [["reply"], ["reply"]]


def test_search_terms_only_go_to_clients_that_advertise_support():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from glider.server.session import Session

    request = AsyncMock(return_value={"elements": TABLE})
    s = SimpleNamespace(request=request, capabilities={"ax.query"}, frame_guard=None)
    for supported in (False, True):
        if supported:
            s.capabilities.add("ax.search")
        assert asyncio.run(Session.ax_query(s, ["post"])) == TABLE
        assert request.await_args.kwargs.get("terms") == (["post"] if supported else None)
    asyncio.run(Session.ax_query(s))
    assert "terms" not in request.await_args.kwargs


def test_identical_misses_skip_scoring_but_changed_controls_are_checked(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    score = Mock(wraps=best_match)
    monkeypatch.setattr("glider.live.resolve.best_match", score)
    query = AsyncMock(side_effect=[TOOLBAR, [dict(c) for c in TOOLBAR], TABLE])
    r = Resolver(query, None, lambda: None)
    r._wait_for_retry = AsyncMock()
    found = asyncio.run(r.find("Post button"))
    assert found.via == "ax" and (found.x, found.y) == (1080, 295)
    assert query.await_count == 3 and score.call_count == 2


# Brave on Windows: an extension's toolbar button is named after the newest
# email, which can say anything ("... posted something new").
BRAVE = [
    dict(role="field", label="Address and search bar", value="https://x.com/home", x=251, y=58, w=1329, h=36),
    dict(role="button", title="Instagram: someone posted something new, like it", x=1728, y=58, w=36, h=36),
    dict(role="button", title="Reload", x=83, y=58, w=36, h=36),
    dict(role="document", title="Home / X", x=0, y=101, w=1920, h=978),
    dict(role="button", title="Like", x=700, y=500, w=40, h=40),
    dict(role="link", title="Lauren's post", x=600, y=300, w=500, h=40),
]


def test_a_control_outside_the_page_loses_to_one_on_it():
    assert match_ax("like button", BRAVE)[0]["title"] == "Like"
    assert match_ax("post", BRAVE)[0]["title"] == "Lauren's post"


def test_asking_for_the_browser_itself_still_finds_its_controls():
    assert match_ax("reload button", BRAVE)[0]["title"] == "Reload"
    assert match_ax("address bar", BRAVE)[0]["label"] == "Address and search bar"
    # Without a page in the list nothing is demoted.
    no_page = [c for c in BRAVE if c["role"] != "document"]
    assert match_ax("Instagram button", no_page)[0]["title"].startswith("Instagram")


def test_the_live_prompt_keeps_tabs_open():
    from glider.live.agent import LIVE_PROMPT

    assert "never press ctrl+w" in LIVE_PROMPT
