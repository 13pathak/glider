"""A control repeated in every item of a feed (X's Like under each post):
the click goes to the item the user is looking at, never to the topmost
control or to the post whose count gives the shortest name."""

from __future__ import annotations

from glider.live.resolve import match_ax, words

PAGE = {"role": "AXWebArea", "label": "Home / X", "x": 0, "y": 80, "w": 1900, "h": 1000}


def post(top: int, height: int, likes: str | None, liked: bool = False) -> list[dict]:
    """A post from `top`, `height` tall, its action bar at its bottom, as X
    lays it out. Posts follow each other with no gap."""
    if liked:
        like = f"{likes} Likes. Liked"
    else:
        like = f"{likes} Likes. Like" if likes else "Like"
    bar = top + height - 40
    return [
        {"role": "AXButton", "label": "12 Replies. Reply", "x": 620, "y": bar, "w": 40, "h": 30},
        {"role": "AXButton", "label": "3 reposts. Repost", "x": 700, "y": bar, "w": 40, "h": 30},
        {"role": "AXButton", "label": like, "x": 800, "y": bar, "w": 40, "h": 30},
    ]


def label(target: str, cands: list[dict], **kw) -> str | None:
    m = match_ax(target, cands, **kw)
    return m and f"{m[0]['label']}@{m[0]['y']}"


# The page shows 80 to 1080. A: only its last 120 px show at the top. B:
# 560 px, all on screen (being read). C: its top 260 px at the bottom, bar
# included. C has no likes, so its button is just "Like".
FEED = [PAGE, *post(-400, 600, "9999"), *post(200, 560, "34"), *post(760, 300, None)]


def test_the_like_of_the_post_on_screen():
    for target in ("like button", "the like button", "Like", "like this post", "the heart", "heart icon"):
        assert label(target, FEED) == "34 Likes. Like@720", target


def test_a_count_does_not_pick_the_post():
    # Before: "Like" (no count) fitted the words best and won from anywhere.
    feed = [PAGE, *post(100, 700, "1234"), *post(800, 300, None)]
    assert label("like button", feed) == "1234 Likes. Like@760"


def test_the_post_with_no_likes_is_liked_when_it_is_the_one_on_screen():
    feed = [PAGE, *post(-300, 450, "1234"), *post(150, 800, None)]
    assert label("like button", feed) == "Like@910"


def test_the_post_scrolled_mostly_away_is_not_it():
    # Before: the topmost Like won, the one of the post that scrolled away.
    feed = [PAGE, *post(-400, 560, "5"), *post(160, 600, "6")]
    assert label("like button", feed) == "6 Likes. Like@720"


def test_without_a_page_the_screen_is_the_view():
    feed = [c for c in FEED if c is not PAGE]
    assert label("like button", feed, view=(0, 1080)) == "34 Likes. Like@720"


def test_ordinals_still_count_in_reading_order():
    assert label("second like button", FEED) == "34 Likes. Like@720"
    assert label("last like button", FEED) == "Like@1020"


def test_other_repeated_controls_follow_the_same_rule():
    assert label("retweet", FEED) == "3 reposts. Repost@720"
    assert label("reply button", FEED) == "12 Replies. Reply@720"


def test_a_liked_post_is_not_liked_again_by_mistake():
    # The post on screen is already liked: its button says "Liked" and fits
    # "like" less than another post's "Like" does; a different post is
    # better than undoing this one's like.
    feed = [PAGE, *post(200, 560, "34", liked=True), *post(760, 300, "2")]
    assert label("like button", feed) == "2 Likes. Like@1020"


def test_a_single_control_is_unchanged():
    cands = [PAGE, {"role": "AXButton", "label": "Post", "x": 10, "y": 900, "w": 60, "h": 30}]
    assert label("post button", cands) == "Post@900"


def test_this_is_not_a_plural():
    assert words("like this post") == ["like", "this", "post"]
    assert words("likes posts") == ["like", "post"]


def test_the_fallbacks_run_side_by_side_so_a_miss_is_quick():
    import asyncio
    import time

    from glider.decide.base import Answer
    from glider.live.resolve import Resolver
    from glider.types import Frame

    class SlowChooser:
        async def decide(self, questions, images=None):
            await asyncio.sleep(0.4)
            q = questions[0]
            return [Answer(name=q.name, kind="choice", choice="none of these", probabilities={"none of these": 0.9})]

    class SlowGrounder:
        name = "fake"
        calls = 0

        async def locate(self, target, frame):
            SlowGrounder.calls += 1
            await asyncio.sleep(0.4)
            return None

    async def ax():
        return [PAGE, *post(200, 560, "3")]

    frame = Frame(b"", 1900, 1080, 0.0)
    r = Resolver(ax, SlowGrounder(), lambda: frame, chooser=SlowChooser())
    t0 = time.perf_counter()
    assert asyncio.run(r.find("the weather widget", wait_s=0)) is None
    # Side by side: about 0.4 s, not 0.8.
    assert time.perf_counter() - t0 < 0.7
    assert SlowGrounder.calls == 1 and r.stats["miss"] == 1


def test_a_choice_that_picks_wins_and_stops_the_grounder():
    import asyncio

    from glider.decide.base import Answer
    from glider.live.resolve import Resolver
    from glider.types import Frame

    class Chooser:
        async def decide(self, questions, images=None):
            q = questions[0]
            pick = next(o for o in q.options if "Repost" in o)
            return [Answer(name=q.name, kind="choice", choice=pick, probabilities={pick: 0.9})]

    stopped = {}

    class Grounder:
        name = "fake"

        async def locate(self, target, frame):
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                stopped["yes"] = True
                raise
            return (1, 1)

    async def ax():
        return [PAGE, *post(200, 560, "3")]

    r = Resolver(ax, Grounder(), lambda: Frame(b"", 1900, 1080, 0.0), chooser=Chooser())

    async def go():
        f = await r.find("share it with my followers", wait_s=0)
        await asyncio.sleep(0)  # let the cancelled grounder see it
        return f

    f = asyncio.run(go())
    assert f is not None and f.via == "ax+choice" and stopped == {"yes": True}


def test_item_words_stay_when_a_name_has_them():
    page = [
        PAGE,
        {"role": "AXButton", "label": "Add a GIF", "x": 10, "y": 900, "w": 40, "h": 30},
        {"role": "AXButton", "label": "Add photos or video", "x": 60, "y": 900, "w": 40, "h": 30},
        {"role": "AXButton", "label": "Delete post", "x": 10, "y": 200, "w": 90, "h": 30},
        {"role": "AXButton", "label": "Delete comment", "x": 10, "y": 300, "w": 90, "h": 30},
        {"role": "AXButton", "label": "New tab", "x": 10, "y": 20, "w": 30, "h": 30},
        {"role": "AXButton", "label": "New message", "x": 10, "y": 400, "w": 90, "h": 30},
    ]
    assert label("add photo", page) == "Add photos or video@900"
    assert label("delete comment", page) == "Delete comment@300"
    assert label("delete the post", page) == "Delete post@200"
    assert label("new message", page) == "New message@400"


def test_the_post_button_does_not_take_like_this_post():
    # X's sidebar "Post" button names one of the words too.
    feed = [*FEED, {"role": "AXButton", "label": "Post", "x": 20, "y": 600, "w": 230, "h": 52}]
    assert label("like this post", feed) == "34 Likes. Like@720"
    assert label("like the second post", feed) == "34 Likes. Like@720"


def test_the_windows_client_shapes():
    # The Windows client names roles "button"/"document" and puts the name
    # in title; its query answer holds no document, so the screen is the view.
    def win(c: dict) -> dict:
        role = {"AXButton": "button", "AXWebArea": "document"}[c["role"]]
        return {"role": role, "title": c["label"], **{k: c[k] for k in ("x", "y", "w", "h")}}

    feed = [win(c) for c in FEED if c is not PAGE]
    m = match_ax("like button", feed, view=(0, 1080))
    assert m and (m[0]["title"], m[0]["y"]) == ("34 Likes. Like", 720)
