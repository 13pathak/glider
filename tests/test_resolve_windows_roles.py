"""Target lookup on Windows and Linux, whose clients name roles plainly
("button", "field") where the matcher's role sets use the macOS names."""

import asyncio

from freefall.decide.base import Answer
from freefall.live.resolve import Resolver, match_ax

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
