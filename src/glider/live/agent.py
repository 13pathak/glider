"""The always-on live session: one realtime model hears the user and watches
the screen; its function calls become Glider line commands.

    mic PCM ──────────────┐
    screen frames (≤fps) ─┼─> LiveBackend (Gemini Live / OpenAI Realtime / Qwen)
                          │         │ tool calls          │ transcripts, audio
                          │         v                     v
                          │   act / find / check / say / task   -> client bubble, speaker
                          │     │      │      │            └─ delegate -> planner loop
                          │     │      │      └─ Decider (Decisions API)
                          │     │      └─ Resolver: AX tree -> grounding model
                          │     └─ Session.live_act -> safety gate -> computer.commands
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import contextvars
import json
import re
import sys
import time
from dataclasses import dataclass, field, replace
from io import BytesIO
from typing import Any

from PIL import Image, ImageChops

from .. import draw, instant, web_targets
from ..audio import local_speech
from ..audio.utterance import is_stop
from ..commands import POINTER, VERB_ALIASES, Command, Rejected, parse_line, quote
from ..decide.base import Question
from ..decide.local import risky
from ..timeline import NOTED, says_wrong
from ..types import Frame, ToolSpec
from .base import PER_MINUTE, LiveBackend, LiveEvent, Usage
from . import (
    cursor,
    desktops,
    everyday,
    glide,
    grid,
    jump,
    later,
    learned,
    misheard,
    numbers,
    scroll,
    shot,
    snap,
    tabs,
    windows,
)
from .ear import Ear, names_control, short_command
from .early import Early
from .later import Later
from .resolve import BUTTON_ROLES, STOP, Found, Resolver, looks_like_browser, outside_page, role_of, visible_name
from .resolve import _inside as on_control
from .resolve import click_point, describe
from .resolve import words as resolve_words
from .said import name_of, unsaid, unsaid_key
from .tags import Tags

DESKTOP_HELP = (
    """
Windows desktops ("switch desktop", "next desktop", "desktop 2") are not browser tabs: act(["desktop switch"]), act(["desktop next"]), act(["desktop previous"]) or act(["desktop 2"]), never ctrl+tab or win keys. The Start menu or the Windows button: act(["press win"]).
"""
    if sys.platform == "win32"
    else ""
)

SHOT_HELP = (
    """
Screenshots, as lines of act:
    screenshot    screenshot from cursor to "last words"    screenshot from "first words" to "last words"
  The first saves the whole screen, the others a part of a page, with words as they stand on the screen ("from here" or "from there" is the cursor). They go to Pictures > Screenshots and to the clipboard, ready to paste. Never say you cannot take one, and take one only when asked.
"""
    if sys.platform == "win32"
    else ""
)

CURSOR_HELP = (
    """
To move the mouse by a direction, with nothing named to move it to, as lines of act:
    cursor right    cursor left a little    cursor up a lot    cursor far right    cursor top left corner    cursor center    cursor down 200 pixels
  Once for each request. move @"target" is for a thing on the screen.
To click where the mouse is ("click here"): click here    double click here    right click here
To drag what is under the mouse, such as a scroll bar or a slider ("click and drag down"): drag down    drag down a lot    drag up a little    drag right 200 pixels
  One line does all of it: it holds the button and lets go. Never send click here and cursor down for it.
A grid is not the numbers: when the user says "grid", send show grid, never show numbers. They see its squares, you do not: show grid    grid 47B (they read it out: the mouse goes there)    grid 47B top left (they name a point of it: top left, top, middle, bottom right ...)    click number 47B (they say click too)    click number 47B top left    grid 47 (a number alone: that square opens)    grid back    hide grid
When the user asks you to learn, train or teach their voice: learn my voice
"""
    if sys.platform == "win32"
    else ""
)

LATER_HELP = (
    """
Apps, pages and waiting, as lines of act:
    open "Notepad"    (an installed app, a folder or a web address, and it comes to the front)
    switch to "Word"    (a window or browser tab that is open already, by its program or title)
    jump "refund policy"    (the page scrolls to those words, wherever on it they are; the same line again goes to the next place)
    wait for "Upload complete" 600    wait gone "Processing" 600    (words as they will stand on the screen, and the seconds to wait at most)
  A button or link the user names may be further down the page, out of view: click @"its name" as usual and Glider scrolls to it by itself.
  Put what comes after a wait in the same act: ["wait for \\"Upload complete\\" 600", "click @\\"Publish\\""]. Glider then waits by itself and goes on without you, so end your turn. Only when the user asks for something to happen later. They end it with "scratch that", or you with: stop waiting
"""
    if sys.platform == "win32"
    else ""
)

KEEP_HELP = (
    """Only when the user asks to keep scrolling, one line starts it and the page moves by itself until they say stop: keep scrolling down    keep scrolling up    scroll faster    scroll slower    pause scrolling    resume scrolling    stop scrolling
  "Mouse scroll" (the user's mouse, below or above the middle, moves the page): mouse scroll"""
    if sys.platform == "win32"
    else """Only when the user asks to keep scrolling or browse a feed, never stop after one scroll: send several at once (act(["scroll down", "wait 1200", "scroll down", "wait 1200", "scroll down"])) and call act again the same way until the user says stop or you have seen what the task needs."""
)

LIVE_PROMPT = f"""You are Glider, a voice and screen assistant on the user's {"Windows PC" if sys.platform == "win32" else "Mac"}. You hear the user live and see their screen as a video (about one frame per second; the newest frame is the current screen).

Act as soon as the request is clear. For repeated buttons wait for the full item description. Include the user's position, author or quoted text, e.g. click @"Download button for Invoice 24" or click @"Like button on the second post". Never pick the first by default. If the item is unclear or changed, ask which one and stop. Never retry a toggle. Keep spoken replies to a few words and never read out coordinates.

Tools:
- act(lines): run Glider command lines in order, one per item:
    click @"target"    double @"target"    rightclick @"target"    move @"target"    scroll down    scroll up 2
    type "text"        press enter         press {"ctrl" if sys.platform == "win32" else "cmd"}+a       wait 300
    select "exact words on the page"    (drags over them; add 2 for the second place they show: select "rate" 2)
  @"target" is a short description of a visible element ("search field", "Search button", "second result"); Glider locates it, so never call find before act: it only makes the user wait. A ref from find (@t1) also works. Never write pixel coordinates.
  To fill a field: click @"the field", then type "text", then press enter if it should submit.
  To select or highlight text on a web page, use select "the exact words" (as they appear, any case); never double-click or press shift+arrows to select.
  scroll down / scroll up (optionally a count: scroll down 3) scrolls the page: in a feed to the next post, in an article nearly a screen. When the user's mouse is on a pop-up or a side panel, the same line scrolls that. Only a separate panel they name needs a target: scroll @"the panel" down.
  "Scroll a little" or "to the next post" is one scroll. {KEEP_HELP}
- find(target): only to answer whether an element exists or where it is; returns a ref like t1.
- check(question): yes/no question about the current screen, answered by a fast verifier. Use it to confirm an outcome instead of guessing.
- say(text): show a short message on screen (for things the user must read).
- draw(lines): draw on the user's screen to show where, never acting, one line per item:
    circle @"target" 30    step 1 @"target" "Type here"    label @"target" "This one"    arrow 40 40 @"target"
    answer "a written answer with details"    clear
  @"target" becomes the target's centre. Drawings fade after a few seconds; Esc clears them.
- task(op, text): op "delegate" hands long or multi-app jobs to the planner (it works while you keep talking; you get a note when it ends), "add" notes a task for later, "status" lists tasks, "stop" stops the delegated job.

In a browser use its keys, never toolbar clicks: {"ctrl" if sys.platform != "darwin" else "cmd"}+t new tab, {"ctrl" if sys.platform != "darwin" else "cmd"}+l address bar, {"ctrl" if sys.platform != "darwin" else "cmd"}+r reload, {"alt+left" if sys.platform != "darwin" else "cmd+["} back, ctrl+tab / ctrl+shift+tab next / previous tab, {"ctrl" if sys.platform != "darwin" else "cmd"}+shift+t reopen a closed tab. Extension buttons sit next to them and can be named anything.
{DESKTOP_HELP}{SHOT_HELP}{CURSOR_HELP}{LATER_HELP}
Close a pop-up, menu or compose box with press escape (or its close button); never press ctrl+w or ctrl+f4 unless the user asks to close a tab: they close the whole tab.

An act that returns ok is done, even if the screen takes a moment to show it: never send the same act again unless the user asks.

When act is not sure which control you mean it clicks nothing and lists the real ones, e.g. @t7 button "Reply" (Ann), number 1. If the user's words settle it, act again with that ref: click @t7. If not, ask which number. Never pick just any.

Numbers: act(["show numbers"]) puts a number on everything that can be clicked, only when the user says "numbers" (for "grid" it is act(["show grid"])), and act(["hide numbers"]) takes them away, only when the user asks for that. When the user wants them on screen all the time: act(["always show numbers"]). They may be there already, by a setting: "click 115" is act(["click number 115"]). The user sees them and you do not: that is normal, never say so. When the user then says a number, act(["click number 7"]). Glider may hear the number itself and click first; then you are told it is done.

If a tool fails, fix it or tell the user in a few words. If the user corrects you, follow the correction. Spelled letters ("J E V") mean that exact word."""

ACT_LINE_LIMIT = 12
# A found position with no control behind it is used this long at most.
REF_FRESH_S = 10.0
# `scroll down` / `scroll up 3`: the page under the middle of the screen,
# with no target to find. One step is about half a screen.
PAGE_SCROLL = re.compile(r"^scroll\s+(up|down|left|right)(?:\s+(\d{1,2}))?\s*$", re.I)
PAGE_SCROLL_STEP_PX = 480
# `scroll @"the chat list" down`, or with pixels. A target that is the page
# itself needs no lookup.
PANEL_SCROLL = re.compile(
    r"""^scroll\s+@(?:"([^"]+)"|'([^']+)')\s+(?:(up|down)(?:\s+(\d{1,2}))?|(-?\d+)[ ,]+(-?\d+))\s*$""", re.I
)
RAW_SCROLL = re.compile(r"^scroll\s+\d+[ ,]+\d+[ ,]+0[ ,]+(-)?\d+\s*$", re.I)
THE_PAGE = re.compile(
    r"\b(?:page|feed|timeline|screen|main|content|article|website|web ?site|document|posts?|tweets?|body|middle)\b",
    re.I,
)
PAGE_SCROLL_MAX_STEPS = 10
# Page scrolling is one scroll per thing the user says, unless their words
# (every fragment heard since they started speaking: the transcript arrives
# in pieces, often after Live has acted) ask for more. "A little" is a
# shorter scroll.
KEEP_SCROLLING = re.compile(
    r"\b(?:keep|continu\w*|until|till|through|browse|several|few|times|twice|thrice|\d+)\b"
    r"|\bto\s+the\s+(?:top|bottom|end)\b|\ball\s+the\s+way\b",
    re.I,
)
SCROLL_THE_PAGE = re.compile(r"\b(?:the|this) (?:main |whole )?(?:page|article)\b", re.I)
LITTLE_SCROLL = re.compile(r"\b(?:little|bit|slightly|tiny|smidge)\b", re.I)
LITTLE_SCROLL_PX = 200
# A click on the browser's new-tab button, however Live names it: the key is
# certain, a toolbar click can land on an extension ("Checker Plus").
NEW_TAB_TARGET = re.compile(
    r"^(?:the\s+)?(?:(?:open\s+)?(?:a\s+)?new[\s-]+tab|plus|\+|add[\s-]+tab)"
    r"(?:\s+(?:button|icon|sign))?(?:\s+(?:in|on|at)\s+(?:the\s+)?(?:tab\s*(?:bar|strip)|top|toolbar))?$",
    re.I,
)
CLICK_TARGET = re.compile(r'^click\s+@"([^"]+)"\s*$', re.I)
# `select "variable-rate mortgages"`: select that text on the page.
SELECT_TEXT = re.compile(
    r"""^select\s+(?:the\s+)?(?:text\s+)?@?(?:"([^"\n]{1,200})"|'([^'\n]{1,200})')(?:\s+#?([1-9]))?\s*[.]?$""", re.I
)
FIND_OPEN_MS = 1300
SELECT_NOT_BROWSER = (
    "select works on a web page in a browser only: here, say what to select instead of guessing with double-clicks"
)
MOD_KEY = "ctrl" if sys.platform != "darwin" else "cmd"
# A target is looked for again for this long when the screen may still be
# changing (an action just ran, or a frame changed lately): the control is
# often about to appear. On a still screen one look is enough.
FIND_WAIT_S = 1.5
STILL_S = 0.8
# A page shows a selection a moment after the button goes up.
SELECTED_WAIT_S = (0.06, 0.12, 0.25)
TEXT_READY_S = (0.4, 0.8)
# Controls a mouse button that goes down and up on them presses.
PRESSED = frozenset(BUTTON_ROLES - {"AXLink"} | {"AXComboBox", "AXSlider"})
# "Keep going" starts the page moving this long after it was scrolled. While it
# moves and nobody talks, the model gets a frame only this often: every one
# is new, and each counts against the user's quota.
GLIDE_FRAME_S = 10.0
GLIDE_HELP = "Say “faster”, “slower”, “wait” or “stop”."
MOUSE_HELP = "Mouse scroll is on: move the mouse down or up. Click to stop."
GLIDING = "The page is moving by itself already. Wait for the user."
# One click was asked for: after it worked, the model gets no other until the
# user speaks. On 25 Dec 2026 a request of three words was clicked four times.
ONE_CLICK = re.compile(
    r"(?:(?:please|glider|hey|now|ok|okay|and|just|can you|could you)[ ,]+)*"
    r"(?:(?:double|right|left)[ -]?)?(?:click|press|tap|hit|select|choose|pick|like)\b(?P<what>.*)",
    re.I | re.S,
)
SEVERAL = re.compile(
    r"\b(?:and|then|after|all|each|every|both|twice|thrice|times|again|until|till|keep|several|first|posts|buttons|links"
    r"|boxes|items)\b|,",
    re.I,
)
ONE_CLICK_WORDS = 7
CLICKED_ONCE = "Not clicked: the one click the user asked for is done. End your turn and wait for them."
PACED_ONCE = "Not changed again: one step for one request. End your turn and wait for the user."
CLICK_VERBS = ("click", "double", "rightclick")
# A name, then words outside its quotes: `click @"Save" button`.
AFTER_NAME = re.compile(r'^((?:click|double|rightclick|move)\s+)@"([^"]+)"[\s,]+([^\W\d_][^"@=#]{0,60}?)[.,;]?$', re.I)
KIND_WORD = re.compile(r"(?:button|link|tab|icon|field|menu|menu item|item|checkbox|box|image|option)", re.I)
# How long numbers stay: all of them, or the few a click could have meant.
NUMBERS_S = 45.0
# "Next" and "again" go on scrolling this long after a scroll.
SCROLL_ON_S = 40.0
# Between two desktop switches, and tenths of a second to see that it switched.
DESKTOP_STEP_S = 0.35
DESKTOP_LOOKS = 12
OFFERED_S = 25.0
# The model may call for words already done here this long after; it repeats
# itself for seconds (seen 6 s after "hide numbers"). New speech ends this.
EAR_FIRST_S = 12.0
SHOT_SAVED = "Screenshot saved and copied"
EAR_DID = "Already done: Glider heard the user itself and did it. End your turn without acting."
# Words count toward "the user said so" for this long; their transcript is
# waited for this many tenths of a second.
SAID_S = 20.0
WORDS_WAIT = 10
WINDOW = "window"  # in a status: its title is not for the log or the model
# "Right" and "a bit more" go on moving the mouse this long after a move.
CURSOR_ON_S = 20.0
# Words with which the user can mean "take the numbers away", or "show them anew".
HIDE_WORDS = re.compile(
    r"\b(?:hide|remove|clear|clean|close|off|away|cancel|never ?mind|no|not|don't|stop|without|rid|dismiss|delete"
    r"|erase|disappear|gone|done|enough)\b",
    re.I,
)
SHOW_WORDS = re.compile(r"\b(?:show|display|put|give|bring|again|refresh|redo|update|numbers|grid)\b", re.I)
CLICK_SAID = re.compile(r"\b(?:click|tap|press|open|hit)\b", re.I)
GRID_S = 60.0  # how long a grid stays
KEPT = "Numbers stay on screen now. Say “click” and a number, or “hide numbers” to turn them off."
NOT_KEPT = "Numbers are off. Say “always show numbers” to have them back."
NUMBERS_WORD = re.compile(r"\bnumbers?\b", re.I)
POINT_WAIT_S = 0.5  # for an app to say what is in a part that is only pointed at
NO_MOUSE = "the mouse is used by voice only while Glider sees the whole screen and may use it"
OFFLINE_CLICK = re.compile(r"(?:please )?(?:click|tap|press|open)(?: on)?(?: the)? ([^\"]{2,80})$", re.I)
OFFLINE_ONLY = "That needs Live's model. Without it: “show numbers”, “click” and a name, “scroll down”, “go back”."
# After this many misses for one request, trying again has not helped.
MISSES_LIMIT = 3
GIVE_UP = "Stop trying: tell the user what you could not find, then wait."
# The lookups a tool call made (tier and ms only), for its live_tool log.
_FINDS: contextvars.ContextVar[list | None] = contextvars.ContextVar("live_finds", default=None)


REPEAT_S = 6.0
REPEAT_LIMIT = 3
REPEAT_SKIPPED = (
    "Not run again: this exact act just worked. The screen may take a moment to show it; wait for the user."
)


def _one_page_scroll(batch: tuple[str, ...]) -> str | None:
    """Collapse only page scrolls and their waits. Leave mixed commands intact."""
    first = None
    for line in batch:
        if match := PAGE_SCROLL.fullmatch(line.strip()):
            first = first or f"scroll {match.group(1)}"
        elif not re.fullmatch(r"wait\s+\d+", line.strip(), re.I):
            return None
    return first


# A line written as the whole call, `act(["screenshot"])`. On 23 Dec 2026 the
# model sent one three times in a row, 5 s, before it sent the line alone.
_WRAPPED = re.compile(r"\s*act\s*\(\s*(?:lines\s*=\s*)?(\[.*\]|\".*\"|'.*')\s*\)\s*;?\s*", re.S)


def act_lines(lines: list[str] | str | None) -> list[str]:
    """The lines of an act, out of any `act([...])` written around them."""
    if isinstance(lines, str):
        # A list as text (`["a", "b"]`) can hold more than one line.
        lines = [lines] if _WRAPPED.fullmatch(lines) else lines.splitlines()
    out: list[str] = []
    for line in lines or []:
        m = _WRAPPED.fullmatch(str(line))
        if not m:
            out.append(str(line))
            continue
        try:
            inner = ast.literal_eval(m[1])
        except (ValueError, SyntaxError):
            # Quotes that do not match: 'screenshot from cursor to "it's here"'.
            inner = re.sub(r"^\[?\s*[\"']|[\"']\s*\]?$", "", m[1]).replace('\\"', '"')
        out += [str(x) for x in inner] if isinstance(inner, (list, tuple)) else [str(inner)]
    return [line for line in out if line.strip()]


def act_key(args: dict) -> tuple[str, ...]:
    """An act's lines, normalised, to spot the same act sent twice. Kept in
    memory only: typed text never goes to the run log."""
    lines = act_lines(args.get("lines"))
    key = []
    for line in lines:
        parts = str(line).split(maxsplit=1)
        if not parts:
            continue
        verb = VERB_ALIASES.get(parts[0].lower(), parts[0].lower())
        tail = parts[1].rstrip() if len(parts) > 1 else ""
        # Shortcuts are case insensitive. Text, URLs and target labels are data.
        if verb == "press" and not tail.startswith("#"):
            tail = " ".join(tail.lower().split())
        key.append(f"{verb} {tail}" if tail else verb)
    return tuple(key)


@dataclass
class _LastAct:
    key: tuple[str, ...]
    finished: float
    skips: int = 0


def fail_kind(error: object) -> str:
    """The kind of a failed tool call for the run log: a fixed word, never
    the error text (it can hold a target's name or typed text)."""
    e = str(error or "")
    m = re.match(r"([A-Z][A-Za-z]*(?:Error|Exception|Timeout)):", e)
    if m:
        return m.group(1)
    # The client's refusal code (`click 810 725 (error: stale_target: ...)`):
    # a fixed word before its message, never the message.
    m = re.search(r"\(error: ([a-z][a-z_]{2,39})(?=[:)])", e)
    if m:
        return m.group(1)
    low = e.lower()
    for key, kind in (
        ("skipped: interrupted", "interrupted"),
        ("no longer where its number was", "moved"),
        ("no control has the number", "no_such_number"),
        ("no square has the number", "no_such_number"),
        ("no numbers are on screen", "no_numbers"),
        ("the user must say", "must_be_said"),
        ("ask which one", "unclear"),
        ("could not find", "not_found"),
        ("unknown ref", "unknown_ref"),
        ("not raw coordinates", "raw_coordinates"),
        ("bad line", "bad_line"),
        ("not a command", "bad_line"),
        ("bad arguments", "bad_arguments"),
        ("unknown tool", "unknown_tool"),
        ("accepts at most", "too_many_lines"),
        ("in a browser only", "not_browser"),
        ("no lines", "no_lines"),
        ("busy", "busy"),
        ("said stop", "heard_stop"),
        ("talking over", "barged_in"),
        ("stopped by the user", "stopped"),
        ("cancelled", "cancelled"),
        ("off_target", "off_target"),
        ("denied", "denied"),
        ("refused", "refused"),
        ("timeout", "timeout"),
        ("timed out", "timeout"),
        ("no screen frame", "no_frame"),
        ("no answer", "no_answer"),
    ):
        if key in low:
            return kind
    return "other"


def ear_says(status: str) -> str:
    """A failed command, for the user, not the model."""
    m = re.search(r"\(error: (.*)\)$", status)
    why = (m[1] if m else status.split(". ")[0]).split("; ")[0]
    return (why[:1].upper() + why[1:])[:200] or "That did not work"


OUT_RATE = 24_000  # the agent's voice, PCM16 mono, to the client
# Agent voice counts as still playing this long after its estimated end:
# the client starts playing a little after the audio arrives here.
PLAYBACK_SLACK_S = 1.0
NOT_PLAYING = float("-inf")
BARGED_IN = "stopped: the user started talking over you"
HEARD_STOP = "refused: the user said stop; nothing runs until they ask again"

TOOLS = [
    ToolSpec(
        "act",
        'Run Glider command lines in order (click @"target", type "text", press KEY, scroll down, scroll up 2, wait). Use @"description" or a find ref instead of coordinates.',
        {
            "type": "object",
            "properties": {
                "lines": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": f"One command per item, at most {ACT_LINE_LIMIT} per call.",
                }
            },
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "find",
        "Check whether a UI element is on screen. Not needed before act, which finds its own targets. Returns a ref (t1, t2...), or found=false.",
        {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]},
    ),
    ToolSpec(
        "check",
        "Ask a fast verifier a yes/no question about the current screen, e.g. 'Does the result list show Jev?'.",
        {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
    ),
    ToolSpec(
        "say",
        "Show a short message to the user on screen.",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    ),
    ToolSpec(
        "draw",
        'Draw on the user\'s screen to show where (circle, arrow, step badge, label, answer card, clear). Never acts. Use @"description" for a place.',
        {
            "type": "object",
            "properties": {
                "lines": {"type": "array", "items": {"type": "string"}, "description": "One draw line per item."}
            },
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "task",
        "Task list and delegation. op: delegate (planner runs a long job in the background), add, status, stop.",
        {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["delegate", "add", "status", "stop"]},
                "text": {"type": "string"},
            },
            "required": ["op"],
        },
    ),
]

_VERB = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?([A-Za-z_]+)\b")
REF = re.compile(r'(?:(?<=^)|(?<=[\s(,]))@(?:"([^"]+)"|\'([^\']+)\'|(t\d+)\b)')
# Lines whose @"target" / @tN become coordinates: pointer actions, and
# Guide's `point` (it shows a place, never acts), whose target is only the
# word right after it: `point "instruction"` is text and stays verbatim.
REF_VERBS = POINTER | {"point"}
RAW_TOLERANCE_PX = 16
# "right click @x", "right-click @x", "right @x", "left click @x", "double
# click @x": how Live writes clicks when it does not use the verbs.
CLICK_WORDS = re.compile(r"^\s*(?:(right|left|double)[\s-]*click\b|(right)(?=\s+@))", re.I)
# A key or shortcut as `press` takes it ("ctrl+t", "enter"): safe to log.
KEY_NAME = re.compile(r"[a-z0-9]{1,12}(?:\+[a-z0-9]{1,12}){0,3}")


def click_words(line: str) -> str:
    """`right click @"x"` -> `rightclick @"x"`, `left click` -> `click`,
    `double click` -> `double`."""
    m = CLICK_WORDS.match(line)
    if not m:
        return line
    word = (m.group(1) or m.group(2)).lower()
    verb = {"right": "rightclick", "left": "click", "double": "double"}[word]
    return verb + line[m.end() :]


# A click on one thing Live named without the exact `@"name"` form. Only the
# writing is mended: the name is looked up like any other. A digit, `(`, `#`
# or `[` starts a position or an element, which stay as they are.
_NAMED_CLICK = re.compile(r"^\s*(click|double(?:click)?|rightclick|move)\s+(?:on\s+)?(.+?)\s*$", re.I)
_QUOTED = re.compile(r"""^@?\s*(?:"((?:[^"\\]|\\.)+)"|'([^']+)')\s*[.,;]?$""")
_BARE = re.compile(r"^(@?)([^\W\d_][^\"@\\]{0,79}?)[.,;]?$")
# Words that name nothing, a position, or a second step: never a target.
_NO_NAME = re.compile(
    r"^(?:here|there|it|this|that|left|right|middle|mouse)$|=|\d+\s*[, ]\s*\d+|\bthen\b"
    r"|\band\s+(?:press|type|click|scroll|wait)\b",
    re.I,
)
_CURLY = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"})


def named_click(line: str) -> str:
    """`click "Save"`, `click @Save button` or `click @"Save".` ->
    `click @"Save"`: a refused line costs another call to the model, about a
    second. Any other line is unchanged."""
    m = _NAMED_CLICK.match(click_words(line))
    if not m:
        return line
    verb, rest = m.group(1), m.group(2)
    if re.fullmatch(r"@?t\d+[.,;]?", rest, re.I):
        return f"{verb} @{rest.strip('@.,;').lower()}"
    if re.match(r"@?t\d+\b", rest, re.I):
        return line  # a ref and an option: `click @t1 right`
    if q := _QUOTED.match(rest) or _QUOTED.match(rest.translate(_CURLY)):
        name = re.sub(r"\\(.)", r"\1", q.group(1)).replace('"', "'") if q.group(1) else q.group(2)
    elif (b := _BARE.match(rest)) and not _NO_NAME.search(b.group(2)):
        name = b.group(2)
    else:
        return line
    name = name.strip()
    return f'{verb} @"{name}"' if name else line


def _verb_of(line: str) -> str:
    word = click_words(line.strip()).split(maxsplit=1)[0].lower() if line.strip() else ""
    return VERB_ALIASES.get(word, word)


def pressed_keys(lines: list[str]) -> list[str]:
    """The keys of an act's `press` lines, for the run log: key names only,
    never typed text (an element press `press #N` is left out)."""
    out = []
    for line in lines:
        parts = str(line).split(maxsplit=1)
        if len(parts) == 2 and VERB_ALIASES.get(parts[0].lower(), parts[0].lower()) == "press":
            key = parts[1].strip().lower().replace(" ", "")
            if KEY_NAME.fullmatch(key):
                out.append(key)
    return out[:8]


# Read when the user begins to speak (_get_ready), and used up to so long after.
READY_S = 3.0
SLOW_PAGE_S = 0.6  # from about 0.7 s on, the read delays other commands (27 Dec 2026)
NOTICE_S = 8.0  # the model does what was said this soon, or it was for something else
NUMBER_PHRASES = {"grid": "show grid", "show": "show numbers"}
GLIDE_PHRASES = {("on", 0): "keep scrolling", ("pace", 1): "faster", ("pace", -1): "slower"}


@dataclass
class _Preview:
    started: float
    at: float
    context: tuple
    key: object
    task: asyncio.Task


class _Ready:
    """The page, or what can be clicked, being read while the user speaks."""

    def __init__(self, t: float, changes: int, act_t: float | None, read, page: bool = False, full: bool = False):
        self.t, self.changes, self.act_t, self.page, self.full = t, changes, act_t, page, full
        self.task = asyncio.create_task(self._run(read))

    async def _run(self, read) -> list[dict] | None:
        try:
            return await read()
        except Exception:
            return None  # read again when it is needed


@dataclass
class LiveMetrics:
    started_t: float = 0.0
    frames_sent: int = 0
    frames_skipped: int = 0
    crops_sent: int = 0
    audio_s: float = 0.0
    tool_calls: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    decisions: int = 0
    decision_tokens: int = 0
    interrupts: int = 0
    errors: list[str] = field(default_factory=list)
    speech_events: list[tuple[float, bool]] = field(default_factory=list)


def voiced(pcm: bytes, threshold: float = 0.01) -> bool:
    """Cheap energy check on PCM16LE (RMS over full scale)."""
    import array
    import math

    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2][:4800])  # first 100 ms is plenty
    if not a:
        return False
    return math.sqrt(sum(x * x for x in a[::4]) / len(a[::4])) / 32768 > threshold


def diff_box(
    prev: Image.Image | None, cur: Image.Image, threshold: int = 24
) -> tuple[float, tuple[int, int, int, int] | None]:
    """(changed fraction 0..1, bounding box in `cur` pixels) between frames."""
    if prev is None or prev.size != cur.size:
        return 1.0, (0, 0, cur.width, cur.height)
    w = 160
    h = max(1, round(cur.height * w / cur.width))
    a = prev.convert("L").resize((w, h))
    b = cur.convert("L").resize((w, h))
    d = ImageChops.difference(a, b).point(lambda v: 255 if v > threshold else 0)
    box = d.getbbox()
    if box is None:
        return 0.0, None
    sx, sy = cur.width / w, cur.height / h
    full = (int(box[0] * sx), int(box[1] * sy), int(box[2] * sx) + 1, int(box[3] * sy) + 1)
    frac = (box[2] - box[0]) * (box[3] - box[1]) / (w * h)
    return frac, full


QUEUED_AFTER_DENY = "skipped: an earlier action was denied, so this one did not run"

# Outcome words that mean the line did not run. They also appear inside text
# the user asked to type, so only the outcome is inspected, never the command.
_ACT_FAIL = ("denied", "error", "skipped", "busy", "refused")


def _escaped(text: str, i: int) -> bool:
    """Whether the quote at text[i] is escaped: an odd run of backslashes
    before it. quote() writes a name ending in a backslash as two backslashes
    and then the closing quote, which is not escaped."""
    n = 0
    while i - n - 1 >= 0 and text[i - n - 1] == "\\":
        n += 1
    return n % 2 == 1


def _trailing_group(text: str) -> str | None:
    """The text inside the last balanced parenthesis group at the end of
    `text`, or None. Parentheses inside double-quoted text (element names,
    typed text; inner quotes are backslash-escaped) do not count."""
    if not text.endswith(")"):
        return None
    depth, quoted = 0, False
    for i in range(len(text) - 1, -1, -1):
        c = text[i]
        if c == '"' and not _escaped(text, i):
            quoted = not quoted
        elif quoted:
            continue
        elif c == ")":
            depth += 1
        elif c == "(":
            depth -= 1
            if depth == 0:
                return text[i + 1 : -1]
    return None


def act_denied(status: str) -> bool:
    """True when one `act` or `draw` result says the safety gate or the user
    denied that line: a bare `denied: ...` or the brain's trailing
    `(denied: ...)` group."""
    text = (status or "").strip()
    if text.startswith("denied"):
        return True
    return (_trailing_group(text) or "").startswith("denied")


def act_failed(status: str) -> bool:
    """True when one `act` result says that line did not run.

    A result is either a bare outcome (`busy: ...`, `denied: ...`) or a command
    plus the outcome the brain appends (`type "busy" (ok)`,
    `click 1 2 (denied: risk 1.00 (not confirmed))`).
    """
    text = (status or "").strip()
    if not text or text == "no result":
        return True
    # Only the brain's own trailing group counts: a reason can quote an
    # element name such as button "Send (ok)", which must never read as ok.
    outcome = _trailing_group(text)
    if outcome is None or not outcome.startswith((*_ACT_FAIL, "ok", "pointer ")):
        # No outcome group the brain wrote (bare "busy: ...", or a status
        # that cannot be read): fail closed, so it never lets a batch go on.
        return not text.endswith("(ok)")
    if outcome.startswith("ok"):
        return False
    if outcome.startswith("pointer "):
        kind = outcome.split()[1].rstrip(",") if len(outcome.split()) > 1 else ""
        return kind not in {"done", "pressed"}
    return outcome.startswith(_ACT_FAIL)


class LiveAgent:
    def __init__(
        self,
        session,
        backend: LiveBackend,
        resolver: Resolver,
        decider,
        *,
        crop_below: float = 0.3,
        keepalive_s: float = 60.0,
        idle_gap_s: float = 3.0,
        busy_hold_s: float = 4.0,
        burst_s: float = 2.0,
        speak: bool = False,
    ):
        self.s = session
        self.backend = backend
        self.resolver = resolver
        self.decider = decider
        self.crop_below = crop_below
        self.keepalive_s = keepalive_s
        # Frame pacing (LiveKit-style): the backend's max fps while the user
        # speaks or the agent acts, one frame per `idle_gap_s` otherwise.
        self.idle_gap_s = idle_gap_s
        self.busy_hold_s = busy_hold_s
        # For `burst_s` after an act line ran, changed frames go out at the
        # backend's `burst_fps` (public #71): the next step usually depends
        # on what the action just changed on screen.
        self.burst_s = burst_s
        # Spoken replies are opt-in: the model's voice goes to the client only
        # when it asked for it (live.start speak: true); transcripts always do.
        self.speak = speak
        self.last_voice_t = -1e9
        self.last_tool_t = -1e9
        self.trace: list[dict[str, Any]] = []
        self.metrics = LiveMetrics()
        self.refs: dict[str, Found] = {}
        # When each ref was found: (clock, frames changed so far).
        self._ref_at: dict[str, tuple[float, int]] = {}
        self._moved_t: float | None = None  # last scroll or key press sent
        self.tasks: set[asyncio.Task] = set()
        self._tool_tasks: dict[str, asyncio.Task] = {}
        self._cancelled_calls: set[str] = set()
        # Answers to finished calls by id (the newest 64): a call the
        # server delivers again, after a reconnect, gets its answer again
        # and never runs a second time.
        self._answered: dict[str, dict] = {}
        self._last_act: _LastAct | None = None
        self.board: numbers.Board | None = None  # the numbers on screen now
        self._board_task: asyncio.Task | None = None
        self.hand: everyday.Hand | None = None  # for tests; Windows itself otherwise
        self.window_hand: windows.Hand | None = None  # the same
        self._which: windows.Which | None = None  # asked which window or tab is meant
        self.later = Later(self)  # what waits for something else to happen first
        self._jumped: tuple[float, str, int] | None = None  # the last jump: when, the words, which place
        self.tags = Tags(self)  # the numbers that stay, by the user's setting
        # Controls to put numbers on once the act has failed, and whether the
        # user must say so before one of them is clicked.
        self._to_show: list[tuple[Found, str]] = []
        self._must_say = False
        self._turns = 0  # how often the user has begun to speak
        self.ear: Ear | None = None  # hears numbers without the model
        self._ear_did: float | None = None  # when it last did what the user said
        self._ear_text = ""
        self._ear_raw = ""  # the same as it was written, before what was learned
        self._ear_status = ""  # how the last scroll heard here went
        self.early = Early(self)  # does what can be undone before the user is surely done
        self.learned = learned.Learned()  # how this computer writes what the user says
        self.lesson: learned.Lesson | None = None
        self._unused: tuple[str, float] | None = None  # heard here last and no command: the words, when
        self._ready: _Ready | None = None
        self._preview: _Preview | None = None
        self.fast_voice = getattr(getattr(session, "cfg", None), "fast_voice", False) is True
        self._page_read_s = 0.0  # how long the page last took to say where things are
        self._wheel_t: float | None = None  # when the wheel first turned for this scroll
        self._last_desktop = float("-inf")  # when the model last switched one
        self._last_shot = float("-inf")  # when the model last took a screenshot
        self._model_moved = float("-inf")  # and moved the mouse by a direction
        self._picked: tuple[float, int] = (float("-inf"), 0)  # the last square: when, its number
        self._model_picked: tuple[float, int] = (float("-inf"), 0)  # the model's last click on a number
        self._snapped = ""  # what the last part of a square stood for: one | asked | middle | spot
        self._last_move: tuple[float, cursor.Ask, int] | None = None  # when, what, how far
        # Where Glider last left the mouse, in the screen's own pixels, and
        # whether the user had asked for that place. None: not known.
        self._left_at: tuple[tuple[int, int], bool] | None = None
        self._said: list[tuple[float, str]] = []  # what the user said lately
        self.offline = getattr(backend, "offline", False) is True
        self._misses = 0  # lookups that found nothing since the user last spoke
        self._offered: set[str] = set()  # refs listed for the user's latest request
        self._sent_frame_t: float | None = None
        # What the user said since they last started speaking (all fragments),
        # and whether a page scroll already ran for it.
        self._heard = ""
        self._words_changed = asyncio.Event()
        self._reported = ""  # the part of it that is in the private report
        self._scrolled = False
        self._scroll_px = PAGE_SCROLL_STEP_PX
        self._last_way: tuple[float, str] | None = None  # when, and which way
        self._model_scrolled = float("-inf")
        self._scroller: scroll.Scroller | None = None
        self.glide: glide.Glide | None = None  # "keep scrolling", while it runs or waits
        self._glide_task: asyncio.Task | None = None
        self._glide_told = False
        self._by_words: tuple[int, asyncio.Task] | None = None  # the turn whose transcript showed a grid
        self._paced = -1  # `_spoken()` when the model last made it faster or slower
        self._heard_from = float("inf")  # when the speech `_heard` holds began
        self._ear_from = float("inf")
        self._clicked = -1  # how often the user had spoken when the model last clicked
        self.repeated_calls = 0
        self.loops: list[asyncio.Task] = []
        self.audio_q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=1000 if self.fast_voice else 500)
        self.act_lock = asyncio.Lock()
        # Bumped when an act or draw line is denied. A call queued behind the
        # denied one (waiting on act_lock) sees it change and does not run.
        self.denials = 0
        self.last_act_t: float | None = None
        self.agent_text = ""
        self.user_text = ""
        self.closed = False
        # Full-duplex models (gemini-live-duplex-1) send no `interrupted` and
        # cancel no tool calls: the agent does both when the user talks.
        self.duplex = getattr(backend, "full_duplex", False) is True
        self.playing_until = NOT_PLAYING  # session clock: estimated end of the voice sent
        self._barged: set[str] = set()  # call ids cancelled by a barge-in
        # Set by a spoken "stop" until the user speaks again: the agent's
        # voice is dropped and its tool calls (duplex ones come late) refused.
        self.heard_stop = False

    # ---------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        # Load on-device speech while the provider connects. No audio arrives
        # before Live is ready. A failed connection must not leave a worker.
        if self._numbers_ok():
            self.ear = Ear.local(self._heard_here, self.s.clock.now)
            if self.ear is not None:
                self.ear.early, self.ear.began = self.early.heard, self._get_ready
                self.ear.knows, self.ear.careful = self._knows, self._careful
                self.ear.early_enabled = getattr(self.s.cfg, "stt_early", "auto") != "off"
                if self.fast_voice:
                    self.ear.accelerate(self._prepare_voice, self._drop_preview)
                self.loops.append(asyncio.create_task(self.ear.run()))
        try:
            await self.backend.connect(LIVE_PROMPT, TOOLS)
        except BaseException:
            for task in self.loops:
                task.cancel()
            await asyncio.gather(*self.loops, return_exceptions=True)
            raise
        self.metrics.started_t = self.s.clock.now()
        self.loops += [
            asyncio.create_task(self._events()),
            asyncio.create_task(self._frames()),
            asyncio.create_task(self._audio()),
        ]
        if getattr(self.s, "keep_numbers", False) is True and self._numbers_ok():
            self.tags.start()

    async def close(self) -> None:
        self._report_heard()
        self.closed = True
        self.cancel_tools()
        self._drop_ready()
        await self.tags.stop()
        await self.hide_numbers()
        # A provider disconnect initiates shutdown from the event loop task itself.
        others = [t for t in self.loops if t is not asyncio.current_task()]
        for t in others:
            t.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        if self.ear is not None and not self.fast_voice and not local_speech.is_local(self.s.cfg.stt):
            await asyncio.to_thread(local_speech.release)  # only the ear used it
        await self.backend.close()

    def cancel_tools(self) -> list[asyncio.Task]:
        """Cancel the running tool calls and return them, so a caller can wait
        until they have let go of the session. The calling task is left
        alone: `task stop` is itself a tool and has to finish Session.stop
        and send its reply."""
        self._drop_glide()
        self.later.drop()
        caller = asyncio.current_task()
        cancelled = [t for t in list(self.tasks) if t is not caller and not t.done()]
        if self._preview is not None:
            cancelled.append(self._preview.task)
            self._preview = None
        for t in cancelled:
            t.cancel()
        if isinstance(self.ear, Ear) and (task := self.ear.discard()) is not None:
            cancelled.append(task)
        return cancelled

    def feed_audio(self, pcm: bytes) -> None:
        """Client mic PCM16 24 kHz. Never blocks the receive loop."""
        if self.closed:
            return
        # Timestamp and feed the local recognizer at receipt. A slow upload
        # must not delay a local command or make old speech look recent.
        self.metrics.audio_s += len(pcm) / 2 / 24000
        if voiced(pcm):
            self.last_voice_t = self.s.clock.now()
        if self.ear is not None:
            self.ear.feed(pcm)
        try:
            self.audio_q.put_nowait(pcm)
        except asyncio.QueueFull:
            pass

    # ------------------------------------------------------------------- pumps
    async def _audio(self) -> None:
        while True:
            pcm = await self.audio_q.get()
            if pcm is None:
                return
            await self.backend.send_audio(pcm, 24000)

    def frame_gap(self) -> float:
        """Seconds between frames right now (see __init__)."""
        now = self.s.clock.now()
        fast = 1.0 / max(0.05, self.backend.max_fps)
        if self.last_act_t is not None and now - self.last_act_t < self.burst_s:
            burst = getattr(self.backend, "burst_fps", self.backend.max_fps)
            return min(fast, 1.0 / max(0.05, burst))
        if self.glide is not None and not self.glide.waits and now - self.last_voice_t > 3.0 and not self.tasks:
            return max(fast, self.idle_gap_s, GLIDE_FRAME_S)
        busy = now - self.last_voice_t < 1.0 or now - self.last_tool_t < self.busy_hold_s or bool(self.tasks)
        return fast if busy else max(fast, self.idle_gap_s)

    def frame_held(self, f: Frame) -> bool:
        """True while the client holds frames, or for a frame from before the
        hold cleared (Session.frame_hold): such a frame is never sent, at any
        rate. Without a session hold check, nothing counts as held."""
        hold = getattr(self.s, "frame_hold", None)
        return hold is not None and hold(f) is not None

    async def _frames(self) -> None:
        """Change-gated frames at <= the backend's fps (paced by activity);
        crops of small changes for backends that bill each image separately."""
        ring = self.s.ring
        last_seq, last_sent, prev = 0, -1e9, None
        while True:
            f = await ring.wait_for(lambda f, after=last_seq: f.seq > after, timeout=5)
            if f is None:
                f = ring.newest()
                idle = getattr(self.backend, "idle_s", 0.0)
                # While the client holds frames the newest one may be stale:
                # never resend it as if it were the screen now.
                held = getattr(self.s, "frames_held", None) is not None or (f is not None and self.frame_held(f))
                if f is not None and prev is not None and idle > self.keepalive_s and not held:
                    await self.backend.send_frame(f)  # keeps the 120 s idle timer away
                continue
            # Wait out the gap, but wake early when the user starts talking.
            while (wait := self.frame_gap() - (time.monotonic() - last_sent)) > 0:
                await asyncio.sleep(min(wait, 0.1))
            f = ring.newest()
            last_seq = f.seq
            if self.frame_held(f):
                self.metrics.frames_skipped += 1
                continue
            try:
                with Image.open(BytesIO(f.jpeg)) as im:
                    img = im.convert("RGB")
            except Exception:
                continue
            frac, box = diff_box(prev, img)
            if box is None:
                self.metrics.frames_skipped += 1
                continue
            send, note = f, ""
            if self.backend.prefers_crops and prev is not None and frac < self.crop_below:
                send, note = self._crop(f, img, box)
                self.metrics.crops_sent += 1
            if await self.backend.send_frame(send, note):
                self._sent_frame_t = f.t
                self.metrics.frames_sent += 1
                last_sent = time.monotonic()
                prev = img

    def _crop(self, f: Frame, img: Image.Image, box) -> tuple[Frame, str]:
        x0, y0, x1, y1 = box
        pad = 24
        x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
        x1, y1 = min(img.width, x1 + pad), min(img.height, y1 + pad)
        buf = BytesIO()
        img.crop((x0, y0, x1, y1)).save(buf, "JPEG", quality=75)
        note = f"Screen update: only the region x={x0} y={y0} w={x1 - x0} h={y1 - y0} of the {img.width}x{img.height} screen changed; this image is that region."
        return Frame(
            buf.getvalue(), x1 - x0, y1 - y0, f.t, seq=f.seq, meta=dict(f.meta, crop=[x0, y0, x1 - x0, y1 - y0])
        ), note

    async def _events(self) -> None:
        async for ev in self.backend.events():
            try:
                await self._on_event(ev)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.metrics.errors.append(f"{type(exc).__name__}: {exc}"[:200])
            if ev.kind == "closed":
                if self.s.live is self:
                    await self.s.live_stop(disconnected=True)
                return

    async def _on_event(self, ev: LiveEvent) -> None:
        s = self.s
        if ev.kind == "tool_call":
            if ev.call_id and (ev.call_id in self._tool_tasks or ev.call_id in self._answered):
                # The same call again (a reconnect that resends it): never a
                # second click. A running call answers when it finishes.
                self.repeated_calls += 1
                self.trace.append({"t": round(s.clock.now(), 3), "repeated_call": ev.name})
                if ev.call_id in self._answered:
                    await self._reply(ev, self._answered[ev.call_id])
                return
            if self.heard_stop:
                self.trace.append({"t": round(s.clock.now(), 3), "refused_after_stop": ev.name})
                await self._reply(ev, {"ok": False, "error": HEARD_STOP})
                return
            t = asyncio.create_task(self._tool(ev))
            self.tasks.add(t)
            if ev.call_id:
                self._tool_tasks[ev.call_id] = t

            def _done(task: asyncio.Task, cid: str = ev.call_id) -> None:
                self.tasks.discard(task)
                if cid:
                    self._cancelled_calls.discard(cid)
                    self._barged.discard(cid)
                    # Cancelled before it answered: still never run again.
                    self._answered.setdefault(cid, {"ok": False, "error": "cancelled"})
                    if self._tool_tasks.get(cid) is task:
                        self._tool_tasks.pop(cid, None)

            t.add_done_callback(_done)
        elif ev.kind == "tool_cancel":
            for cid in ev.args.get("ids") or ():
                cid_str = str(cid)
                task = self._tool_tasks.get(cid_str)
                if task is not None and not task.done():
                    self._cancelled_calls.add(cid_str)
                    task.cancel()
        elif ev.kind == "transcript_in":
            self.user_text = (self.user_text + ev.text) if not ev.final else ev.text
            self.trace.append({"t": round(s.clock.now(), 3), "user": self.user_text[-200:]})
            await s.emit("live.transcript", role="user", text=self.user_text[-400:], final=ev.final)
            self._heard = (self._heard + " " + ev.text)[-600:]
            self._words_changed.set()
            self._grid_by_words()
            # Not a reason to allow a repeat: the transcript can arrive seconds
            # after the user stopped talking. Speech itself (activity) is.
            if ev.final and self.duplex and is_stop(ev.text):
                await self._spoken_stop()
            elif self.ear is None and self.glide is not None:
                # Nothing hears "stop" on this computer: do not wait for the model.
                ask = glide.command(self.user_text, on=True)
                if ask is not None and ask.kind in ("stop", "wait"):
                    await self._glide(ask, "model")
        elif ev.kind == "transcript_out":
            # What Glider heard and did itself needs no answer, and the model's
            # can be wrong: "I am not able to see the numbers", after the click.
            if self.heard_stop or self._ear_was_first():
                return
            self.agent_text += ev.text
            await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=False)
        elif ev.kind == "audio_out":
            if self.speak and not self.heard_stop and not self._ear_was_first():
                now = s.clock.now()
                self.playing_until = max(now, self.playing_until) + len(ev.audio) / 2 / OUT_RATE
                await s.emit_media(3, ev.audio)
        elif ev.kind == "activity":
            self.metrics.speech_events.append((s.clock.now(), ev.active))
            self.trace.append({"t": round(s.clock.now(), 3), "vad": "start" if ev.active else "end"})
            if not ev.active:
                self._last_act = None  # the user spoke: the same act may be wanted again
            if ev.active:
                self._turns += 1
                self._report_heard()
                if self._heard.strip():
                    self._said.append((s.clock.now(), self._heard))
                self.user_text = ""
                self._heard = self._reported = ""
                # The model's server says so a little late; `Ear` knows when.
                began = getattr(self.ear, "started_t", float("-inf"))
                self._heard_from = began if s.clock.now() - began < 2.0 else s.clock.now()
                self._ear_text = ""
                self._scrolled = False
                self._misses = 0
                self._offered = set()
                if self.duplex:
                    self.heard_stop = False
                    await self._barge_in()
            await s.emit("live.activity", who="user", active=ev.active)
        elif ev.kind == "interrupted":
            # Discard the partial reply before either turn_complete or the next reply arrives.
            self.agent_text = ""
            self.playing_until = NOT_PLAYING
            self.metrics.interrupts += 1
            await s.emit("live.activity", who="agent", active=False, interrupted=True)
        elif ev.kind == "turn_complete":
            self._report_heard()
            if self.agent_text.strip():
                self.trace.append({"t": round(s.clock.now(), 3), "agent": self.agent_text[-200:]})
                await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=True)
            self.agent_text = ""
        elif ev.kind == "usage" and ev.usage:
            self.metrics.usage.add(ev.usage)
        elif ev.kind == "error":
            self.metrics.errors.append(ev.text[:200])

    def _report_heard(self) -> None:
        """What the live model heard, once per utterance, in the user's own
        private report (reports.py) when that is on."""
        report, text = getattr(self.s, "timeline", None), self._heard.strip()
        if report is None or not text or text == self._reported:
            return
        self._reported = text
        began = self._heard_from
        report.heard(text, "live", began if began != float("inf") else None)
        if self.ear is None and says_wrong(text):
            report.wrong("live")

    async def _barge_in(self) -> None:
        """The user started talking on a full-duplex backend, which sends no
        `interrupted` and cancels nothing itself: tool calls still running
        stop before their next line and answer that the user talked over
        them, and while the agent's voice is still playing the client is
        told to drop it (`interrupted`), as the server does on other models."""
        s = self.s
        for cid, task in list(self._tool_tasks.items()):
            if not task.done():
                self._barged.add(cid)
                task.cancel()
        if s.clock.now() < self.playing_until + PLAYBACK_SLACK_S:
            self.playing_until = NOT_PLAYING
            self.agent_text = ""
            self.metrics.interrupts += 1
            self.trace.append({"t": round(s.clock.now(), 3), "barge_in": True})
            await s.emit("live.activity", who="agent", active=False, interrupted=True)

    async def _spoken_stop(self) -> None:
        """The user's whole utterance was a stop word ("stop", "arrête"...):
        stop like Esc twice (tools, a delegated job), drop the agent's queued
        voice, and refuse its tool calls until the user speaks again."""
        if self.heard_stop:
            return  # the other recognizer already stopped this turn
        s = self.s
        self.heard_stop = True
        self.playing_until = NOT_PLAYING
        self.agent_text = ""
        self.trace.append({"t": round(s.clock.now(), 3), "spoken_stop": True})
        await s.emit("live.activity", who="agent", active=False, interrupted=True)
        await s.stop()

    # ------------------------------------------------------------------- tools
    async def _tool(self, ev: LiveEvent) -> None:
        t0 = self.s.clock.now()
        voice_t = self.last_voice_t  # before this call: speech may go on while it runs
        self.last_tool_t = t0
        handler = {
            "act": self.tool_act,
            "find": self.tool_find,
            "check": self.tool_check,
            "say": self.tool_say,
            "task": self.tool_task,
            "draw": self.tool_draw,
        }.get(ev.name)
        _FINDS.set([])
        # Sample at request time. A newer frame may be sent while this call runs.
        frame_t = self._sent_frame_t
        try:
            result = await handler(**ev.args) if handler else {"ok": False, "error": f"unknown tool {ev.name}"}
        except asyncio.CancelledError:
            if ev.call_id in self._cancelled_calls:
                self._cancelled_calls.discard(ev.call_id)
                raise
            barged = ev.call_id in self._barged
            self._barged.discard(ev.call_id)
            result = {"ok": False, "error": BARGED_IN if barged else "stopped by the user"}
            await self._reply(ev, result)
            raise
        except TypeError as exc:
            result = {"ok": False, "error": f"bad arguments: {exc}"[:200]}
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        done = self.s.clock.now()
        self.last_tool_t = done
        self.metrics.tool_calls.append(
            {"t": t0, "done_t": done, "name": ev.name, "args": ev.args, "ok": bool(result.get("ok", True))}
        )
        self.trace.append(
            {"t": round(t0, 3), "ms": round((done - t0) * 1000), "tool": ev.name, "args": ev.args, "result": result}
        )
        self._log_tool(ev, t0, done, result, voice_t, frame_t)
        await self._reply(ev, result)

    def _repeat(self, key: tuple[str, ...]) -> dict | None:
        """Called under act_lock. Only real executions start a six-second window."""
        last = self._last_act
        if last is None or last.key != key:
            return None
        if last.skips < REPEAT_LIMIT and self.s.clock.now() - last.finished > REPEAT_S:
            return None
        last.skips += 1
        # A sustained loop stays blocked for this act until speech or a different act.
        note = REPEAT_SKIPPED if last.skips < REPEAT_LIMIT else "Stop retrying. End this turn and wait for the user."
        return {"ok": True, "done": [], "repeat": True, "skips": last.skips, "note": note}

    def _log_tool(
        self, ev: LiveEvent, t0: float, done: float, result: dict, voice_t: float, frame_t: float | None
    ) -> None:
        """One `live_tool` run-log event per tool call, so a slow Live action
        shows where its time went: `after_voice_ms` is from the last voiced
        audio the brain got to the model's call (end-of-speech wait, the
        model and the network), `ms` is Glider's own part (find, safety
        gate, the client doing it). Only when session logs are on."""
        tel = getattr(self.s, "telemetry", None)
        if tel is None:
            return
        ends = [t for t, active in self.metrics.speech_events if not active and t <= t0]
        fields = {
            "name": ev.name,
            "ms": round((done - t0) * 1000),
            # -1e9 until the first voiced audio (a typed or scripted call).
            "after_voice_ms": round((t0 - voice_t) * 1000) if voice_t > -1e8 else None,
            "after_vad_end_ms": round((t0 - ends[-1]) * 1000) if ends else None,
            "ok": bool(result.get("ok", True)),
        }
        if frame_t is not None:
            fields["sent_frame_age_ms"] = max(0, round((t0 - frame_t) * 1000))
        if not fields["ok"]:
            fields["fail"] = fail_kind(result.get("error"))
        if result.get("repeat"):
            fields["repeat"] = True
            if "skips" in result:
                fields["repeat_count"] = result["skips"]
        finds = _FINDS.get()
        if finds:
            # Each lookup's tier (ax, ax+choice, grounder:..., miss) and ms.
            fields["finds"] = finds[:8]
        if ev.name == "act":
            # Verbs only: typed text and element names stay out of the run log.
            lines = act_lines(ev.args.get("lines"))
            fields["verbs"] = [str(line).split(maxsplit=1)[0][:16] for line in lines if str(line).strip()][:8]
            keys = pressed_keys(lines)
            if keys:
                fields["keys"] = keys  # key names only ("ctrl+t"), never typed text
        try:
            tel.event("live_tool", **fields)
        except Exception as exc:  # a log write never breaks a Live action
            self.metrics.errors.append(f"live_tool log: {exc}"[:200])

    async def _reply(self, ev: LiveEvent, result: dict) -> None:
        if ev.call_id:
            self._answered[ev.call_id] = result
            while len(self._answered) > 64:
                self._answered.pop(next(iter(self._answered)))
        try:
            await self.backend.send_tool_result(ev.call_id, ev.name, result)
        except Exception as exc:
            self.metrics.errors.append(f"tool reply: {exc}"[:200])

    def _ref(self, found: Found) -> str:
        key = f"t{len(self.refs) + 1}"
        self._keep_ref(key, found)
        return key

    def _keep_ref(self, key: str, found: Found) -> None:
        self.refs[key] = found
        self._ref_at[key] = (self.s.clock.now(), self.s.ring.changes)

    def _still(self, key: str) -> bool:
        """Nothing was done and nothing changed on screen since the ref was found."""
        at, changes = self._ref_at.get(key, (float("-inf"), -1))
        return (
            changes == self.s.ring.changes
            and (self.last_act_t is None or self.last_act_t < at)
            and self.s.clock.now() - at <= REF_FRESH_S
        )

    async def _ref_now(self, key: str) -> tuple[Found | None, str | None]:
        """A ref's target where it is now, never where it was."""
        f = self.refs.get(key)
        if f is None:
            return None, f"unknown ref {key}"
        at, changes = self._ref_at.get(key, (float("-inf"), -1))
        scrolled = self._moved_t is not None and self._moved_t >= at
        if changes != self.s.ring.changes and (self.last_act_t is None or self.last_act_t < at):
            scrolled = True  # the screen changed and not by our doing: the user may have scrolled
        now = await self.resolver.again(f, still=self._still(key), scrolled=scrolled)
        if now is None:
            return None, self._not_found(f.target or f.label, f"@{key} is no longer where it was")
        if now is not f:
            self._keep_ref(key, now)
        return now, None

    async def _near_ref(self, x: int, y: int) -> bool:
        """(x, y) is on something found earlier that is still there."""
        close = lambda f: abs(f.x - x) <= RAW_TOLERANCE_PX and abs(f.y - y) <= RAW_TOLERANCE_PX  # noqa: E731
        key = next((k for k, f in reversed(self.refs.items()) if f.control is None and close(f)), None)
        if key is None:
            return False
        now, _ = await self._ref_now(key)
        return now is not None and now.control is None and close(now)

    def _not_found(self, target: str, what: str = "") -> str:
        why = getattr(self.resolver, "why_missed", lambda _: "")(target).rstrip(".")
        what = what or f"could not find {target!r} on screen"
        self._misses += 1
        options = self._options()
        if not options and self._numbers_ok():
            options = self._like_options()
        parts = [what, why, options]
        if not options and "Ask which" not in why and getattr(self.resolver, "kind", "") == "like":
            parts.append("Ask which one")
        if self._misses >= MISSES_LIMIT:
            parts.append(GIVE_UP.rstrip("."))
        text = ". ".join(p.rstrip(".") for p in parts if p)
        return text + "." if text != what else what

    def _options(self) -> str:
        """The controls the last lookup could have meant, as refs. They go to
        the model only, never to the run log."""
        listed = []
        items = getattr(self.resolver, "options", None) or []
        shown = self._numbers_ok()
        for n, (found, near) in zip(numbers.labels(len(items)), items):
            found.target = found.target or found.label
            key = self._ref(found)
            self._offered.add(key)
            listed.append(f"@{key} {found.label}" + (f" ({near})" if near else "") + (f", number {n}" if shown else ""))
        if not listed:
            return ""
        self._to_show = items
        return (
            "Click one of these by its ref if the user's words settle it, else ask which "
            + ("number (the user sees the numbers now): " if shown else "one: ")
            + "; ".join(listed)
        )

    def _like_options(self) -> str:
        """The Like buttons that show, for the user to pick by number: whose
        Like it is, is never the model's guess."""
        items = getattr(self.resolver, "likes", None) or []
        if not items:
            return ""
        self._to_show = items
        listed = (f"{n}" + (f" ({near})" if near else "") for n, (_, near) in zip(numbers.labels(len(items)), items))
        return "Numbers show on the Like buttons now, ask the user which number: " + "; ".join(listed)

    async def tool_find(self, target: str = "") -> dict:
        f = await self._find(target, wait_s=0.6)
        if f is None:
            why = getattr(self.resolver, "why_missed", lambda _: "")(target)
            return {"ok": True, "found": False, "target": target, **({"why": why} if why else {})}
        await self.s.emit(
            "ink.draw",
            shape="circle",
            params={"x": f.x - 14, "y": f.y - 14, "w": 28, "h": 28},
            color="#4285ff",
            ttl_ms=900,
        )
        return {"ok": True, "found": True, "ref": self._ref(f), "label": f.label, "via": f.via}

    def _find_wait(self) -> float:
        """How long a lookup may wait for its target to appear: none on a
        screen that is still and was seen after the last action."""
        ring = self.s.ring
        newest = ring.newest()
        if newest is None:
            return FIND_WAIT_S
        if self.last_act_t is not None and newest.t <= self.last_act_t + 0.15:
            return FIND_WAIT_S  # no frame since the last action yet
        last = ring.last_changed_t
        if last is not None and self.s.clock.now() - last < STILL_S:
            return FIND_WAIT_S
        return 0.0

    def _reach(self):
        """How a click gets to a control further along the page, if it can."""
        can = getattr(self.s, "reaches_controls", None)
        return self._scroll_to if can is not None and can() is True else None

    async def _scroll_to(self, name: str) -> int | None:
        """The caller holds the acting turn: this moves the page."""
        s = self.s
        if s.frame_hold() is not None:
            return None
        n = await s.reveal_control(name)
        if n == 1:
            await self.hide_numbers()  # they were for the place it left
            self.last_act_t = self._moved_t = s.clock.now()
        return n

    async def _find(self, target: str, wait_s: float | None = None, reach: bool = False) -> Found | None:
        t0 = time.perf_counter()
        wait = self._find_wait() if wait_s is None else min(wait_s, self._find_wait())
        reveal = self._reach() if reach else None
        f = await self.resolver.find(target, wait_s=wait, **({"reveal": reveal} if reveal else {}))
        if f is not None and not f.target:
            f.target = target
        finds = _FINDS.get()
        if finds is not None:
            kind = getattr(self.resolver, "kind", "")
            missed = f"miss:{kind}" if kind else "miss"
            # How sure it was (numbers only) tells a wrong click from a right one later.
            finds.append(
                [f.via if f else missed, round((time.perf_counter() - t0) * 1000), *([round(f.score, 2)] if f else [])]
            )
        return f

    async def _find_named(self, asked: str, desc: str, spoken: web_targets.Request) -> Found | None:
        """The user's words named no control ("the story on inflation"): the
        model's own. A match counts only when its name has some of what the
        user said to tell it apart; "Download" for an invoice that is not
        there is listed, never clicked."""
        r = self.resolver
        listed = getattr(r, "options", None)
        f = await self._find(desc)
        if f is None:
            if not r.options:
                r.options = listed or []
            else:
                r.why_missed(desc)
            return None
        told = {w for w in resolve_words(spoken.scope) if w not in STOP}
        if f.element is not None and told & set(resolve_words(visible_name(f.element))):
            return f
        if f.element is None and f.control is None:
            return f  # the screenshot was asked for the model's full description
        r.options = [(f, "")]
        return None

    # ----------------------------------------------------------------- numbers
    def _numbers_ok(self) -> bool:
        can = getattr(self.s, "shows_numbers", None)
        return can is not None and can() is True

    async def _put(self, board: numbers.Board | None) -> None:
        """These numbers on screen, and no others."""
        was, self.board = self.board, board
        self._to_show = []
        if self._board_task is not None:
            self._board_task.cancel()
            self._board_task = None
        if board is not None or was is not None:
            self.tags.covered()
            await self.s.emit("ink.draw", shape="numbers", params=board.params() if board else {"marks": []})
        if board is not None:
            self._board_task = asyncio.create_task(self._keep(board))

    async def hide_numbers(self) -> None:
        await self._put(None)

    async def keep_numbers(self, on: bool) -> None:
        """The setting "Keep numbers on screen", by voice."""
        if on == self.tags.on:
            return
        self.s.keep_numbers = on
        if on:
            self.tags.start()
        else:
            await self.tags.stop()
        await self.s.emit("settings.changed", keep_numbers=on)
        await self.s.emit("say", text=KEPT if on else NOT_KEPT)

    # ------------------------------------------------------------------- ready
    def _get_ready(self) -> None:
        """The user starts to speak: read now what a command would need first.
        On 27 Dec 2026 a long article took 0.7 s to say where things are, and
        1.8 s before the first scroll on it. The client does one thing at a
        time, so a slow read holds up the sound and any other command: a slow
        page is read ahead only for a user who is scrolling it."""
        s = self.s
        self._drop_ready()
        if self.closed or self.act_lock.locked() or self.glide is not None:
            return
        if self.board is not None:
            if self.board.grid:
                self._ready = _Ready(s.clock.now(), s.ring.changes, self.last_act_t, s.clickable)
            return
        reads = getattr(s, "reads_pages", None)
        if reads is None or reads() is not True:
            return
        scrolling = self._last_way is not None and s.clock.now() - self._last_way[0] < SCROLL_ON_S
        if self._page_read_s > SLOW_PAGE_S and not scrolling:
            return
        full = self._scroller is None or not self._scroller.measured or self._scroller.box is not None
        self._ready = _Ready(s.clock.now(), 0, self.last_act_t, lambda: self._read_page(full), page=True, full=full)

    def _drop_ready(self) -> None:
        if self._ready is not None:
            self._ready.task.cancel()
            self._ready = None

    async def _read_ahead(self, page: bool, full: bool = False) -> list[dict] | None:
        """What was read when the user began to speak, if it still holds."""
        r, s = self._ready, self.s
        if r is None or r.page != page or full and not r.full:
            return None
        if s.clock.now() - r.t > READY_S or r.act_t != self.last_act_t:
            return None
        rows = await asyncio.shield(r.task)
        # A click goes by what shows now. A scroll sees where the page went.
        return rows if page or s.ring.changes == r.changes else None

    async def _areas(self, full: bool = False) -> list[dict] | None:
        rows = await self._read_ahead(True, full)
        return rows if rows else await self._read_page(full)

    async def _read_page(self, full: bool) -> list[dict] | None:
        t0 = time.monotonic()
        try:
            return await self.s.areas(full)
        finally:
            self._page_read_s = time.monotonic() - t0

    async def _clickable(self) -> list[dict] | None:
        rows = await self._read_ahead(False)
        return rows if rows else await self.s.clickable()

    async def _show_offered(self) -> None:
        """Numbers on the controls the last lookup could have meant."""
        items, must_say, self._to_show, self._must_say = self._to_show, self._must_say, [], False
        if items and self._numbers_ok():
            s = self.s
            if self._never_asks() and any(unsaid(f.element, "") for f, _ in items):
                must_say = True  # three "Delete"s: the model does not pick one
            await self._put(
                numbers.Board.of(items, s.clock.now(), s.ring.changes, confirm=must_say, turns=self._spoken())
            )

    async def _keep(self, board: numbers.Board) -> None:
        """Numbers stay only on controls that are still where they were."""
        s = self.s
        ttl = GRID_S if board.grid else NUMBERS_S if board.everything else OFFERED_S
        while self.board is board:
            await asyncio.sleep(0.5)
            if s.clock.now() - board.shown_at > ttl:
                self._board_task = None  # not cancelled by its own _put
                return await self._put(None)
            if board.grid or s.ring.changes == board.seen or self.act_lock.locked():
                continue
            board.seen = s.ring.changes
            rows = await self._rows(board)
            if rows is None or self.board is not board:
                continue
            here = {self._key(r) for r in rows}
            left = {n: m for n, m in board.marks.items() if m.found.element and self._key(m.found.element) in here}
            if len(left) == len(board.marks):
                continue
            if len(left) * 2 < len(board.marks):  # another page, or it scrolled
                self._board_task = None
                return await self._put(None)
            board.marks = left
            await s.emit("ink.draw", shape="numbers", params=board.params())

    @staticmethod
    def _key(el: dict) -> tuple:
        return (role_of(el), name_of(el), *(int(el.get(k) or 0) for k in ("x", "y", "w", "h")))

    async def _rows(self, board: numbers.Board) -> list[dict] | None:
        try:
            return await (self.s.clickable() if board.everything else self.resolver.ax_query())
        except Exception:
            return None

    def _spoken(self) -> int:
        return self._turns + getattr(self.ear, "starts", 0)

    def _unread(self, board: numbers.Board) -> bool:
        """The user has said nothing since these numbers came up, so no number
        the model gives can be one they read there."""
        return self._spoken() == board.turns

    def _said_since(self, t: float) -> str:
        heard = self._heard if self._heard_from > t else ""
        return f"{heard} {self._ear_text if self._ear_from > t else ''}"

    async def _wait_for_words(self, ready, wait_s: float = WORDS_WAIT / 10) -> None:
        """Wake as soon as either transcript supplies the missing words.
        Keep the same deadline even if more fragments keep arriving."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(wait_s):
                while not ready():
                    self._words_changed.clear()
                    await self._words_changed.wait()

    async def _as_said(self, cmd: numbers.Command) -> numbers.Command:
        """The model's `show numbers` and `show grid`, by the user's words. On
        27 Dec 2026 it wrote down "Show grid" 7 times and sent `show numbers`."""
        if cmd.kind not in ("show", "grid"):
            return cmd
        if self._turns:
            await self._wait_for_words(lambda: self._heard.strip(), 0.3)
        said = numbers.command(self._heard, shown=False)
        if said is not None and said.kind in ("show", "grid"):
            return said
        grid, all_ = re.search(r"\bgrid\b", self._heard, re.I), re.search(r"\bnumber", self._heard, re.I)
        if bool(grid) == bool(all_):
            return cmd
        return numbers.Command("grid" if grid else "show")

    def _grid_by_words(self) -> None:
        """The model's transcript says "show grid": that is enough. Its call
        comes later, and may be another one. When more words follow, the grid
        goes again and the model does what they say."""
        said = numbers.command(self._heard, shown=False)
        asks = said is not None and said.kind == "grid"
        if self._by_words is not None and self._by_words[0] == self._turns:
            if not asks:
                turn, showing = self._by_words
                self._by_words = (turn - 1, showing)
                self._run_by_words(self._ungrid(showing))
        elif asks and self.ear is not None and self._numbers_ok() and not self._ear_was_first():
            began = self._heard_from
            self._by_words = (self._turns, self._run_by_words(self._show_by_words(said, began)))

    def _run_by_words(self, work) -> asyncio.Task:
        task = asyncio.create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def _show_by_words(self, cmd: numbers.Command, began: float) -> bool:
        async with self.act_lock:
            shown = self.board
            if self.closed or self.heard_stop or self._ear_was_first() or self.lesson is not None:
                return False
            if shown is not None and shown.grid and shown.shown_at > began:
                return False  # it is there already
            with self.s.live_turn() as held:
                if not held:
                    return False
                self._ear_did = self.s.clock.now()
                status = await self._number(cmd, heard=True)
            self._ear_did = None if act_failed(status) else self.s.clock.now()
        self._log_number(cmd, "words", status, began if began != float("inf") else None)
        return not act_failed(status)

    async def _ungrid(self, showing: asyncio.Task) -> None:
        if await showing and self.board is not None and self.board.grid:
            self._ear_did = None
            await self.hide_numbers()

    async def _not_asked(self, cmd: numbers.Command) -> str | None:
        """The model's `show` or `hide` when the user did not ask for it: what
        to answer instead of doing it. On 23 Dec 2026 it hid the numbers a
        second after it showed them, and numbered everything anew between the
        user's "click 76" and the click."""
        board = self.board
        if cmd.kind == "keep" or cmd.kind == "hide" and board is None and self.tags.on:
            # It changes a setting: only by the user's own word.
            said = lambda: f"{self._heard} {self._ear_text}"  # noqa: E731
            await self._wait_for_words(lambda: NUMBERS_WORD.search(said()))
            if NUMBERS_WORD.search(said()) and (cmd.kind == "keep" or HIDE_WORDS.search(said())):
                return None
            return f"{cmd.kind} numbers (ok, left as they are: the user did not ask for that)"
        if cmd.kind == "pick" or board is None or not (board.everything or board.grid):
            return None
        if cmd.kind == "back" and not self._unread(board):
            return None
        if not self._unread(board):
            # Only what was said since they came up. "Show numbers" itself stays
            # in the transcripts until the next words arrive, and on 24 Dec 2026
            # it had everything numbered anew while the user read a number out.
            said = lambda: self._said_since(board.shown_at)  # noqa: E731
            await self._wait_for_words(lambda: said().strip())
            if self.board is not board:
                return None
            words = said()
            if (HIDE_WORDS if cmd.kind == "hide" else SHOW_WORDS).search(words):
                return None
            if not words.strip() and cmd.kind == "hide":
                return None  # they spoke, and no transcript says what
        why = "the user did not ask to hide them" if cmd.kind == "hide" else "they are on screen already"
        what = "numbers" if board.everything else "grid"
        return f"{cmd.kind} {what} (ok, left as they are: {why}; wait for the user to say one)"

    async def _number(self, cmd: numbers.Command, heard: bool = False) -> str:
        """Do what a number command asks; its status line. The caller holds
        the acting turn. `heard`: the user's own words, not the model's."""
        s = self.s
        line = f"{cmd.verb} number {cmd.n}{cmd.part}" if cmd.kind == "pick" else f"{cmd.kind} numbers"
        failed = lambda why: f"{line} (error: {why})"  # noqa: E731
        if not self._numbers_ok():
            return failed("this app cannot show numbers")
        if cmd.kind == "pick" and not heard and self._picked[1] == cmd.n:
            # The model's call for a square that is picked already, late: on
            # the grid that opened since, its number is another place.
            read = self.board is not None and not self.board.grid and not self._unread(self.board)
            if not read and s.clock.now() - self._picked[0] < REPEAT_S:
                return f"{line} (ok, done already: wait for the user)"
        if cmd.kind in ("grid", "back") or cmd.kind == "pick" and self.board is not None and self.board.grid:
            return await self._grid(cmd, heard)
        if cmd.part:
            return failed("only the squares of a grid have letters")
        if cmd.kind == "keep":
            await self.hide_numbers()
            await self.keep_numbers(True)
            return f"{line} (ok, they stay on screen from now on)"
        if cmd.kind == "hide":
            grids = self.board is not None and self.board.grid is not None
            await self.hide_numbers()
            asked = heard or NUMBERS_WORD.search(f"{self._heard} {self._ear_text}")
            if not grids and not cmd.drop and asked:
                await self.keep_numbers(False)
            return f"{line} (ok)"
        if cmd.kind == "show":
            rows = await s.clickable()
            if not rows:
                return failed("nothing on this screen says it can be clicked")
            now, seen = s.clock.now(), s.ring.changes
            if self.tags.on:  # the same numbers, easier to read
                marks = dict(self.tags.take(rows))
                board = numbers.Board(
                    marks, everything=True, turns=self._spoken(), shown_at=now, read_at=now, seen=seen
                )
            else:
                items = [(Found(*click_point(c, rows), describe(c), "ax", 0.0, element=c), "") for c in rows]
                board = numbers.Board.of(items, now, seen, everything=True, turns=self._spoken())
            was = self.board
            if was is not None and was.everything and board.places() == was.places():
                board.read_from(was)
            await self._put(board)
            return f"{line} (ok, {len(board.marks)} are on screen: wait for the user to say one)"
        board = self.board
        if board is None and self.tags.shown:
            return await self._tag(cmd, line, heard)
        if board is None:
            return failed("no numbers are on screen; show numbers first")
        if (board.confirm or board.everything) and not heard and self._unread(board):
            return failed("the user must say that number themselves; ask and wait")
        mark = board.marks.get(cmd.n)
        if mark is None:
            return failed(f"no control has the number {cmd.n} now")
        verb = board.verb if cmd.verb == "click" else cmd.verb
        rows = await self._rows(board)
        el = mark.found.element
        same = [r for r in rows or [] if (role_of(r), name_of(r)) == (role_of(el), name_of(el))]
        now = next((r for r in same if self._key(r) == self._key(el)), same[0] if len(same) == 1 else None)
        if now is None:
            await self.hide_numbers()
            return failed("it is no longer where its number was; show numbers again")
        return await self._press(now, *click_point(now, rows), verb, line, sure=not board.everything)

    async def _tag(self, cmd: numbers.Command, line: str, heard: bool) -> str:
        """Click the control that has this number all the time. The user read
        it before they spoke: one that is newer, or is on something else by
        now, is not the one they meant."""
        s, n = self.s, cmd.n
        failed = lambda why: f"{line} (error: {why})"  # noqa: E731
        began = self._ear_from if heard else self._heard_from
        if not heard:
            await self._wait_for_words(lambda: numbers.says(self._words_said(), n))
            if not numbers.says(self._words_said(), n):
                return failed("the user must say that number themselves; ask and wait")
        was = self.tags.marks.get(n)
        if was is None or was.aside or was.at > began:
            return failed(f"no control has the number {n} now")
        rows = await s.clickable()
        if not rows:
            return failed("the app does not say what can be clicked; try again")
        named = cmd.raw != n and any(name_of(r).strip() == str(cmd.raw) for r in rows)
        if named:
            return failed(f"{cmd.raw} is a name here and sounds like {n}; say “show numbers” and its number")
        now = self.tags.take(rows).get(n)
        el = now.found.element if now is not None else None
        if el is None or now.at != was.at or name_of(el) != name_of(was.found.element):
            self.tags.stale = True
            return failed("it is no longer where its number was; the user sees new numbers now")
        return await self._press(el, *click_point(el, rows), cmd.verb, line)

    async def _press(self, el: dict | None, x: int, y: int, verb: str, line: str, sure: bool = False) -> str:
        """Click a place the user chose, `el` the control there. `sure`: they
        have confirmed it, or it was offered to them by its name."""
        s = self.s
        if not sure and self._never_asks() and (what := unsaid(el, self._words_said())):
            # "Eleven" heard for "seven" must not delete anything.
            place = Found(x, y, describe(el), "ax", 0.0, element=el)
            await self._put(
                numbers.Board.of(
                    [(place, "")], s.clock.now(), s.ring.changes, confirm=True, verb=verb, turns=self._spoken()
                )
            )
            await s.emit("say", text=f"That is “{what[:80]}”. Say “one” to click it, or “cancel”.")
            return f"{line} (error: that is {what!r}: the user must say one to confirm)"
        await self.hide_numbers()
        if hasattr(s, "clear_live_targets"):
            s.clear_live_targets()
        if el is not None and hasattr(s, "note_live_target"):
            s.note_live_target(x, y, el)
        out = await s.live_act([f"{verb} {x} {y}"])
        status = out[-1] if out else "no result"
        self.last_act_t = s.clock.now()
        self._leaves_mouse()
        self._said.clear()
        return status if act_failed(status) else f"{line} (ok)"

    async def _press_at(self, x: int, y: int, verb: str, line: str, rows: list[dict] | None = None) -> str:
        """Click a point of the screen, whatever is there. What a control says
        it is only stops a click that cannot be undone: an app that does not
        answer is clicked. `rows`: what it has said already."""
        if rows is None:
            with contextlib.suppress(Exception):
                rows = await self._clickable()
        there = [r for r in rows or [] if 0 <= x - r["x"] < r["w"] and 0 <= y - r["y"] < r["h"]]
        return await self._press(min(there, key=lambda r: r["w"] * r["h"], default=None), x, y, verb, line)

    async def _grid(self, cmd: numbers.Command, heard: bool) -> str:
        """Show a grid, open one of its squares, or put the mouse in a lettered
        quarter of one or a square of the opened one (and click, when "click"
        was said)."""
        s, board = self.s, self.board
        self._snapped = ""
        where = f"{cmd.part} {cmd.spot}".strip()
        line = f"grid {cmd.n}{where}" if cmd.kind == "pick" else "show grid" if cmd.kind == "grid" else "grid back"
        failed = lambda why: f"{line} (error: {why})"  # noqa: E731
        place = self._mouse()
        if place is None:
            return failed(NO_MOUSE)
        size = (place[0].width, place[0].height)
        if cmd.kind == "grid":
            shows = grid.whole(size)
        elif board is None or not board.grid:
            return failed("no grid is on screen; show grid first")
        elif board.grid.size != size:
            await self.hide_numbers()
            return failed("the screen changed; show the grid again")
        elif cmd.kind == "back":
            shows = board.grid.outer
            if shows is None:
                await self.hide_numbers()
                return f"{line} (ok)"
        else:
            if not heard and self._unread(board):
                return failed("the user must say that number themselves; ask and wait")
            mark = board.marks.get(cmd.n)
            if mark is None:
                return failed(f"no square has the number {cmd.n}")
            if cmd.part and board.grid.outer is not None:
                return failed("these squares have no letters; say a number alone")
            self._picked = (s.clock.now(), cmd.n)
            if board.grid.outer is not None:
                return await self._to_square(mark.found, cmd, line, heard)
            cell = tuple(mark.found.element.values())
            if cmd.part:
                part = grid.quarter(cell, numbers.PARTS.index(cmd.part))
                return await self._to_part(part, cmd, line, heard)
            shows = board.grid.open(cell)
        was = board
        board = numbers.Board.of_grid(shows, s.clock.now(), s.ring.changes, turns=self._spoken())
        if was is not None and was.grid == shows:
            board.read_from(was)
        await self._put(board)
        return f"{line} (ok, {len(board.marks)} squares are on screen: wait for the user to say one)"

    async def _to_part(self, part: grid.Box, cmd: numbers.Command, line: str, heard: bool) -> str:
        """Put the mouse on the control in this part of the screen, or click
        it. Several to click: number them, and the user says which. None, or a
        point of the part was named: go by the place alone."""
        s = self.s
        x, y = grid.spot(part, cmd.spot or "middle")
        self._snapped = "spot" if cmd.spot else "middle"
        if cmd.spot:
            return await self._to_square(Found(x, y, "", "grid", 0.0), cmd, line, heard)
        click = self._means_click(cmd, heard)
        rows = None
        with contextlib.suppress(Exception):  # pointing does not wait for a slow app
            async with asyncio.timeout(None if click else POINT_WAIT_S):
                rows = await self._clickable()
        frame = s.ring.newest()
        rows = rows or []
        there = snap.meant(rows, part, (frame.width, frame.height)) if frame is not None else []
        if len(there) == 1:
            self._snapped = "one"
            x, y = snap.point(there[0], part, rows)
        elif there and click:
            self._snapped = "asked"
            items = [(Found(*snap.point(r, part, rows), describe(r), "ax", 0.0, element=r), "") for r in there]
            now, turns = s.clock.now(), self._spoken()
            await self._put(numbers.Board.of(items, now, s.ring.changes, everything=True, verb=cmd.verb, turns=turns))
            return f"{line} (error: {len(there)} things are there, say the number of one; wait for the user)"
        return await self._to_square(Found(x, y, "", "grid", 0.0), cmd, line, heard, rows)

    def _means_click(self, cmd: numbers.Command, heard: bool) -> bool:
        """ "Twelve" only points. The model writes "click" for both."""
        return cmd.clicks and bool(heard or CLICK_SAID.search(f"{self._heard} {self._ear_text}"))

    async def _to_square(
        self, spot: Found, cmd: numbers.Command, line: str, heard: bool, rows: list[dict] | None = None
    ) -> str:
        s = self.s
        if self._means_click(cmd, heard):
            status = await self._press_at(spot.x, spot.y, cmd.verb, line, rows)
            if self._snapped != "one":
                self._left_at = None  # a place, not a button: a scroll may be meant for it
        else:
            await self.hide_numbers()
            out = await s.live_act([f"move {spot.x} {spot.y}"])
            status = out[-1] if out else "no result"
            self.last_act_t = s.clock.now()
            self._leaves_mouse(asked=True)
        if act_failed(status):
            return status
        self._last_move = (s.clock.now(), cursor.PICKED, 0)
        return f"{line} (ok)"

    async def _desktop(self, ask: desktops.Ask) -> str:
        """Switch Windows' desktop and look whether it did, or open its Start
        menu. The caller holds the acting turn."""
        line = f"desktop {ask.to}"
        if ask.to == desktops.START:
            await self.hide_numbers()
            out = await self.s.live_act(["press win"])
            self.last_act_t = self._moved_t = self.s.clock.now()
            return status if act_failed(status := out[-1] if out else "no result") else f"{line} (ok)"
        at = desktops.where()
        n = desktops.steps(ask, at)
        if isinstance(n, str):
            return f"{line} (error: {n})"
        await self.hide_numbers()
        for i in range(abs(n)):
            if i:
                await asyncio.sleep(DESKTOP_STEP_S)  # Windows drops a switch during another
            out = await self.s.live_act([f"press win+ctrl+{'right' if n > 0 else 'left'}"])
            self.last_act_t = self._moved_t = self.s.clock.now()
            if act_failed(status := out[-1] if out else "no result"):
                return status
        if at is None:
            return f"{line} (ok)"
        for _ in range(DESKTOP_LOOKS):
            now = desktops.where()
            if now is not None and now[0] == at[0] + n:
                return f"{line} (ok, on desktop {now[0]} of {now[1]})"
            await asyncio.sleep(0.1)
        return f"{line} (error: Windows is still on desktop {(desktops.where() or at)[0]})"

    async def _screenshot(self, ask: shot.Ask) -> str:
        """Save the screen, or the part of it between two ends. The caller
        holds the acting turn."""
        s = self.s
        failed = lambda why: f"{ask.line} (error: {why})"  # noqa: E731
        frame = s.ring.newest()
        display = s.display_rect(frame) if frame is not None and s.takes_shots() else None
        if display is None:
            return failed("screenshots work only while Glider sees the whole screen and may use it")
        ends = None
        if ask.end is not None:
            wide, high = (display[2] - display[0]) / frame.width, (display[3] - display[1]) / frame.height
            ends = []
            for end in (ask.start, ask.end):
                if end == shot.CURSOR:
                    at = shot.cursor()
                    if at is None or not (display[0] <= at[0] < display[2] and display[1] <= at[1] < display[3]):
                        return failed("the mouse is not on this screen; say the first words instead")
                    x, y = at[0] - display[0], at[1] - display[1]
                    ends.append((x, y, x, y))
                    continue
                found = await self._text_ready(end)
                if found is None:
                    return failed("this app does not say where its text is; take the whole screen instead")
                rects = [
                    (
                        round(spot[0][0] * wide),
                        round(spot[0][1] * high),
                        round((spot[-1][0] + spot[-1][2]) * wide),
                        round((spot[-1][1] + spot[-1][3]) * high),
                    )
                    for spot in found[0]
                ]
                if not rects:
                    return failed(f'"{end}" does not show on the screen now; both ends must')
                # The last words: the first place below where it starts.
                below = [r for r in rects if ends and r[3] > ends[0][1]]
                ends.append((below or rects)[0])
        try:
            path = await asyncio.to_thread(shot.take, display, ends)
        except Exception as exc:
            return failed(f"the screenshot was not saved: {type(exc).__name__}")
        return f"{ask.line} (ok, saved as {path.name} and copied)"

    def _mouse(self) -> tuple[Frame, tuple[int, int, int, int], tuple[int, int]] | None:
        """The newest frame, the display it shows and where the mouse is, both
        in the screen's own pixels; None when it cannot be used by voice."""
        s = self.s
        frame = s.ring.newest()
        display = s.display_rect(frame) if frame is not None and s.takes_shots() else None
        at = shot.cursor() if display is not None else None
        return None if at is None else (frame, display, at)

    def _leaves_mouse(self, asked: bool = False) -> None:
        at = shot.cursor() if self.s.takes_shots() else None
        self._left_at = (at, asked) if at is not None else None

    def _pointed(self) -> tuple[int, int, bool] | None:
        """Where the mouse is, in the frame, when a scroll may be meant for
        what is there, and whether the user put it there by voice. None: a
        click or a scroll of Glider's left it there."""
        place = self._mouse()
        if place is None:
            return None
        frame, display, (x, y) = place
        if not (display[0] <= x < display[2] and display[1] <= y < display[3]):
            return None
        asked = False
        if self._left_at is not None:
            (was_x, was_y), by_voice = self._left_at
            if max(abs(x - was_x), abs(y - was_y)) <= scroll.SAME_PLACE:
                asked = by_voice
                if not by_voice:
                    return None
        return (*self._in_frame(x, y, frame, display), asked)

    def _aside(self) -> tuple[int, int, bool] | None:
        """For "keep scrolling": the place that is to move instead of the
        page, and whether it is known to scroll by itself."""
        at = self._pointed()
        if at is None or self._scroller is None:
            return None
        known = self._scroller.knows(at[0], at[1])
        return (at[0], at[1], known) if known or at[2] else None

    @staticmethod
    def _in_frame(x: int, y: int, frame: Frame, display: tuple[int, int, int, int]) -> tuple[int, int]:
        wide, high = (display[2] - display[0]) / frame.width, (display[3] - display[1]) / frame.height
        return (
            min(int((x - display[0]) / wide), frame.width - 1),
            min(int((y - display[1]) / high), frame.height - 1),
        )

    async def _click_here(self, ask: cursor.Click) -> str:
        """Click where the mouse is. The caller holds the acting turn."""
        failed = lambda why: f"{ask.line} (error: {why})"  # noqa: E731
        place = self._mouse()
        if place is None:
            return failed(NO_MOUSE)
        frame, display, (x, y) = place
        if self.board is not None and self.board.grid:
            return failed("say a number of the grid first")
        if not (display[0] <= x < display[2] and display[1] <= y < display[3]):
            return failed("the mouse is not on the screen Glider sees")
        status = await self._press_at(*self._in_frame(x, y, frame, display), ask.verb, ask.line)
        self._left_at = None  # the user's place, not a button's
        return status

    async def _cursor(self, ask: cursor.Ask | cursor.Click) -> str:
        """Move the mouse from where it is, or click there. The caller holds
        the acting turn."""
        if isinstance(ask, cursor.Click):
            return await self._click_here(ask)
        s = self.s
        place = self._mouse()
        if place is None:
            return f"{ask.line} (error: {NO_MOUSE})"
        frame, display, at = place
        x, y, px = cursor.target(ask, at, display, self._last_move[2] if self._last_move else 0)
        x, y = self._in_frame(x, y, frame, display)
        if ask.drag:
            await self.hide_numbers()
            start = self._in_frame(*at, frame, display)
            out = await s.live_act([f"drag {start[0]} {start[1]} {x} {y}"])
        else:
            out = await s.live_act([f"move {x} {y}"])
        status = out[-1] if out else "no result"
        self.last_act_t = s.clock.now()
        self._leaves_mouse(asked=True)
        if act_failed(status):
            return status
        self._last_move = (self.last_act_t, ask, px)
        return f"{ask.line} (ok)"

    async def _text_ready(self, words: str):
        """Where `words` show. A browser starts to say where its text is when
        it is first asked."""
        found = await self.s.text_spots(words)
        for wait in TEXT_READY_S:
            if found is not None:
                break
            await asyncio.sleep(wait)
            found = await self.s.text_spots(words)
        return found

    # ------------------------------------------------------------------- scroll
    async def _wheel(self, x: int, y: int, px: int) -> str | None:
        self._drop_ready()  # the page moves
        if self._wheel_t is None:
            self._wheel_t = self.s.clock.now()
        out = await self.s.live_act([f"scroll {x} {y} 0 {px}"])
        status = out[-1] if out else "no result"
        return status if act_failed(status) else None

    def _frame_size(self) -> tuple[int, int] | None:
        f = self.s.ring.newest()
        return (f.width, f.height) if f is not None else None

    async def _scroll(self, ask: scroll.Ask, by: str = "model", started: float | None = None) -> str:
        """Scroll by what is on the page, else half a screen. The caller holds
        the acting turn."""
        s = self.s
        line = f"scroll {ask.way}" + (f" {ask.count}" if ask.count > 1 else "")
        await self.hide_numbers()
        reads = getattr(s, "reads_pages", None)
        self._wheel_t = status = None
        if self._scroller is not None:
            self._scroller.turned = 0
        paged = reads is not None and reads() is True
        if paged and self._scroller is None:
            self._scroller = scroll.Scroller(self._areas, self._wheel, self._frame_size)
        at = self._pointed() if paged and not ask.page and by != "glide" else None
        if at is not None:
            how, status = "pointer", await self._scroller.under(ask, *at)
            # Put back from the page behind it, the mouse is no longer there.
            if status == "end" and self._scroller.box is not None:
                await s.live_act(["move {1} {2}".format(*self._scroller.box)])
            if self._scroller.box is not None and status is not None:
                self._leaves_mouse(asked=True)
            elif status is not None:
                self._leaves_mouse()
        if status is not None:
            pass
        elif ask.way in ("top", "end"):
            out = await s.live_act([f"press {MOD_KEY}+{'home' if ask.way == 'top' else 'end'}"])
            status = out[-1] if out else "no result"
            how, status = "key", f"error: {status}" if act_failed(status) else "ok"
        elif paged:
            how, status = "page", await self._scroller.move(ask)
            if status is not None:
                self._leaves_mouse()
        if status is None:  # no page to go by: half a screen, in its middle
            size = self._frame_size()
            if size is None:
                return f"{line} (error: no screen frame)"
            px = (LITTLE_SCROLL_PX if ask.little else PAGE_SCROLL_STEP_PX) * ask.count
            error = await self._wheel(size[0] // 2, size[1] // 2, px if ask.way == "down" else -px)
            how, status = "step", f"error: {error}" if error else "ok"
            self._leaves_mouse()
        now = s.clock.now()
        self.last_act_t = self._moved_t = now
        self._scrolled = True
        self._last_way = (now, ask.way)
        ok = not status.startswith("error")
        if by == "model":
            self._model_scrolled = now
            if ok and replace(ask, page=False) == scroll.Ask(ask.way):
                self._notice(f"scroll {ask.way}")
        # The rest of the time the page settles, and the scroll is put right.
        first = {"first_ms": round((self._wheel_t - started) * 1000)} if self._wheel_t and started is not None else {}
        self._log_here("live_scroll", ok, by, started, how=how, end=status == "end", **first)
        if status == "end":
            return f"{line} (ok, nothing more that way)"
        return f"{line} ({status})"

    async def _scroll_back(self, ask: scroll.Ask, little: bool = False) -> str:
        """Take back the scroll just done, all but a `little`. The caller
        holds the acting turn."""
        if self._scroller is not None and self._scroller.can_go_back:
            status = await self._scroller.back(little)
        else:  # it went by half screens
            size = self._frame_size()
            if size is None:
                return "error: no screen frame"
            px = PAGE_SCROLL_STEP_PX * ask.count - (LITTLE_SCROLL_PX if little else 0)
            error = await self._wheel(size[0] // 2, size[1] // 2, -px if ask.way == "down" else px)
            status = f"error: {error}" if error else "ok"
        self.last_act_t = self._moved_t = self.s.clock.now()
        return status

    async def _scroll_panel(self, m: re.Match) -> str:
        """A part of the window by its name, else the page: a panel nobody can
        name is not worth 8 s of looking (22 Dec 2026)."""
        name, dy = m[1] or m[2], int(m[6]) if m[6] else 0
        down = m[3].lower() == "down" if m[3] else dy >= 0
        ask = scroll.Ask("down" if down else "up", min(int(m[4] or 1), scroll.MAX_COUNT))
        f = None if THE_PAGE.search(name) else await self.resolver.find(name, names_only=True)
        if f is None:
            return await self._scroll(ask)
        await self.hide_numbers()
        px = abs(dy) or PAGE_SCROLL_STEP_PX * ask.count
        error = await self._wheel(f.x, f.y, px if down else -px)
        self.last_act_t = self._moved_t = self.s.clock.now()
        self._leaves_mouse(asked=True)  # "scroll down" goes on with it
        return error or f'scroll @"{name}" {ask.way} (ok)'

    # ------------------------------------------------------- "keep scrolling"
    def _glide_ask(self, text: str) -> glide.Ask | None:
        now = self.s.clock.now()
        lately = self._last_way is not None and now - self._last_way[0] < SCROLL_ON_S
        ask = glide.command(text, self.glide is not None, lately)
        if ask is None or self.glide is not None or self._mouse() is not None:
            return ask
        return None  # not on this computer: the model scrolls several times

    def _drop_glide(self) -> asyncio.Task | None:
        task, self.glide, self._glide_task = self._glide_task, None, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            return task
        return None

    async def _end_glide(self) -> None:
        if (task := self._drop_glide()) is not None:
            await asyncio.wait([task], timeout=2.0)

    async def _glide(self, ask: glide.Ask, by: str, started: float | None = None) -> str:
        """Start it, or change how it goes; a status line."""
        s, g = self.s, self.glide
        line = {"mouse": "mouse scroll", "stop": "stop scrolling", "wait": "pause scrolling"}.get(
            ask.kind, "keep scrolling"
        )
        if ask.kind in ("on", "mouse") or ask.kind == "go" and g is None:
            if g is not None and ask.kind == "on" and not g.mouse:
                if ask.way:
                    g.turn(ask.way)
                g.faster(ask.pace)
                g.go()
                return f"{line} (ok)"
            await self._end_glide()
            place = self._mouse()
            hand = glide.hand() if place is not None else None
            if place is None or hand is None:
                return f"{line} (error: {NO_MOUSE})"
            async with self.act_lock:
                pass  # the scroll before it may still be settling
            if s.turn_busy():
                return "busy: another action is running (task stop to cancel it)"
            await self.hide_numbers()
            if self._scroller is None:
                self._scroller = scroll.Scroller(self._areas, self._wheel, self._frame_size)
            last = self._last_way[1] if ask.kind == "go" and self._last_way else ""
            g = self.glide = glide.Glide(
                hand,
                self._scroller,
                at=shot.cursor,
                display=place[1],
                go_to=self._to_page,
                post=self._next_post,
                free=lambda: self._mouse() is not None and s.frames_held is None and not s.turn_busy(),
                say=lambda text: s.emit("say", text=text),
                aside=self._aside,
                way=ask.way or (last if last in ("up", "down") else "down"),
                pace=ask.pace,
                mouse=ask.kind == "mouse",
            )
            self._glide_task = asyncio.create_task(self._run_glide(g))
            if g.mouse:
                await s.emit("say", text=MOUSE_HELP)
            elif not self._glide_told:
                self._glide_told = True
                await s.emit("say", text=GLIDE_HELP)
        elif g is None:
            return f"{line} (ok, nothing was scrolling)"
        elif ask.kind == "stop":
            await self._end_glide()
        elif ask.kind == "wait":
            g.wait()
        elif ask.kind == "pace":
            g.faster(ask.pace)
        else:  # go | way
            if ask.way:
                g.turn(ask.way)
            g.go()
        self._log_here("live_glide", True, by, started, kind=ask.kind)
        if by == "model" and (phrase := GLIDE_PHRASES.get((ask.kind, ask.pace))):
            self._notice(phrase)
        return f"{line} (ok)"

    async def _run_glide(self, g: glide.Glide) -> None:
        t0, why = self.s.clock.now(), "failed"
        try:
            why = await g.run()
            if why:
                await self.s.emit("say", text=why[:200])
        except asyncio.CancelledError:
            why = "stopped"
            raise
        except Exception as exc:
            self.metrics.errors.append(f"glide: {type(exc).__name__}")
        finally:
            if self.glide is g:
                self.glide = self._glide_task = None
            now = self.s.clock.now()
            self.last_act_t = self._moved_t = now
            self._last_way = (now, g.way)
            self._log_here("live_glided", why != "failed", "glide", None, mouse=g.mouse, s=round(now - t0))

    async def _to_page(self, v: scroll.View | None) -> str | None:
        """The wheel goes to what is under the mouse: put it on the page,
        unless it is there. "Mouse scroll" starts from the middle."""
        s, place = self.s, self._mouse()
        if place is None:
            return NO_MOUSE
        frame, display, at = place
        x, y = self._in_frame(*at, frame, display)
        mouse = self.glide is not None and self.glide.mouse
        if v is None and not mouse:
            return None
        if v is not None and not mouse and v.left <= x < v.right and v.top <= y < v.bottom:
            return None
        x, y = (v.x, (v.top + v.bottom) // 2) if v is not None else (frame.width // 2, frame.height // 2)
        async with self.act_lock:
            out = await s.live_act([f"move {x} {y}"])
        self._leaves_mouse()
        status = out[-1] if out else "no result"
        return ear_says(status) if act_failed(status) else None

    async def _next_post(self, way: str) -> str:
        async with self.act_lock:
            with self.s.live_turn() as held:
                if not held:
                    return ""
                status = await self._scroll(scroll.Ask(way), "glide")
        if act_failed(status):
            hands = re.search(r"interrupted|user.input", status)  # the user moved the mouse just then
            return "touched" if hands else ear_says(status)
        return "end" if "nothing more" in status else "ok"

    async def _glide_heard(self, ask: glide.Ask, started: float) -> None:
        s = self.s
        if self.offline:
            await s.emit("live.transcript", role="user", text=self._ear_text[-400:], final=True)
        self._ear_did = s.clock.now()
        status = await self._glide(ask, "ear", started)
        self._ear_did = s.clock.now()
        if act_failed(status):
            self._ear_did = None
            await s.emit("say", text=ear_says(status))

    async def _glide_lines(self, batch: tuple[str, ...]) -> dict | None:
        """The model's lines for it. None: the batch has none, and nothing
        moves the page any more."""
        asks = [a for a in map(glide.line, batch) if a is not None]
        only_scrolls = _one_page_scroll(batch) is not None
        if not asks and only_scrolls and self._mouse() is not None:
            # It answers "keep scrolling" with a scroll or several.
            if self.glide is not None and scroll.command(self._heard) is None and not self._ear_was_first():
                return {"ok": True, "done": [], "note": GLIDING}
            asked = glide.command(self._heard)
            if asked is not None and asked.kind == "on" and not self._ear_was_first():
                asks = [asked]
        if not asks:
            if not self._ear_was_first():
                await self._end_glide()
            return None
        if self._ear_was_first():
            return {"ok": True, "done": [], "note": EAR_DID}
        rest = [line for line in batch if glide.line(line) is None]
        out = {"ok": True, "done": []}
        if rest and _one_page_scroll(tuple(rest)) is None and any(not x.startswith("wait") for x in rest):
            out = await self.tool_act(rest)
            if not out.get("ok"):
                return out
        ask = asks[-1]
        if ask.pace:
            # One "faster" is one step. The model can send it many times over,
            # and "slower" then takes as many to change anything.
            if self._paced == self._spoken():
                if ask.kind == "pace":
                    return {**out, "repeat": True, "note": PACED_ONCE}
                ask = replace(ask, pace=0)
            self._paced = self._spoken()
        status = await self._glide(ask, "model")
        out["done"] = [*out.get("done", []), status]
        if act_failed(status):
            return {**out, "ok": False, "error": status}
        return out

    def _asked(self, text: str) -> tuple[str, Any] | None:
        """The command a whole utterance is here, and of which kind."""
        s = self.s
        if (ask := self._glide_ask(text)) is not None:
            return "glide", ask
        asked = self._which
        if (
            asked is not None
            and s.clock.now() - asked.when < windows.ASK_S
            and (n := windows.choice(text, len(asked.of)))
        ):
            return "window", replace(asked.ask, pick=n)
        board = self.board
        tags = board is None and self.tags.shown
        cmd = numbers.command(
            text, shown=board is not None or tags, grid=board is not None and board.grid is not None, always=tags
        )
        if cmd is not None:
            return "number", cmd
        if s.platform == "windows" and (ask := desktops.command(text)) is not None:
            return "desktop", ask
        # "Again" and "a bit more" go on with the later of a scroll and a move.
        now, scrolled, moved = s.clock.now(), self._last_way, self._last_move
        if scrolled and moved:
            scrolled, moved = (scrolled, None) if scrolled[0] > moved[0] else (None, moved)
        lately = scrolled[1] if scrolled and now - scrolled[0] < SCROLL_ON_S else None
        after = moved[1] if moved and now - moved[0] < CURSOR_ON_S else None
        shots = s.takes_shots()
        if shots and (ask := cursor.click(text, after is not None) or cursor.command(text, after)) is not None:
            return "nudge", ask
        if (ask := scroll.command(text, lately)) is not None:
            return "scroll", ask
        if shots and (ask := shot.command(text)) is not None:
            return "shot", ask
        if s.platform == "windows" and (ask := tabs.command(text)) is not None:
            return "tab", ask
        if s.jumps() and (ask := jump.command(text)) is not None:
            return "jump", ask
        if s.platform == "windows" and (ask := everyday.command(text)) is not None:
            if s.takes_shots() or not (ask.by_window or ask.by_media):
                return "everyday", ask
        if shots and (ask := windows.command(text)) is not None:
            return "window", ask
        return None

    def _knows(self, text: str) -> bool:
        """Whether `text` is a command here. In a lesson nothing is."""
        text = self.learned.meant(text)
        return self.lesson is None and (short_command(text) or self._asked(text) is not None)

    def _careful(self, text: str) -> bool:
        """A square of the grid, or a button's name: "53 A" must not be taken
        for another."""
        if names_control(text):
            return True
        kind, ask = self._asked(self.learned.meant(text)) or ("", None)
        return kind == "number" and ask.kind == "pick" and self.board is not None and self.board.grid is not None

    async def _heard_here(self, text: str, started: float, early: bool = False) -> None:
        """An utterance `Ear` transcribed on this computer. Numbers are done
        at once; the model, which heard it too, is then told so. `early`: it
        may go on (early.py)."""
        if self.closed or self.heard_stop:
            return
        s = self.s
        if await self._lesson_heard(text):
            return
        was, text = text, self.learned.meant(text)
        if not early and await self.early.went_on(text, started):
            return
        before, self._ear_raw = self._ear_raw, was
        self._ear_text, self._ear_from = text, started
        self._words_changed.set()
        report = getattr(s, "timeline", None)
        if self.duplex and is_stop(text):
            if report is not None:
                report.heard(text, "pc", started, known=True)
            return await self._spoken_stop()
        if report is not None and says_wrong(text):
            self.learned.forget(before)
            self._ear_did = s.clock.now()  # a remark, not a request: the model does nothing for it
            report.wrong("pc")
            return await s.emit("say", text=NOTED)
        if not early:
            if (rest := await self.later.heard(text)) is None:
                return
            text = rest
        kind, ask = self._asked(text) or ("", None)
        if kind == "tab" and not (await self._prepared(ask, started) or await self._in_browser()):
            kind = ""
        named, asked = [], self._which
        if not early:
            self._which = None  # the question is for the next words only
        if kind == "window":
            named = await self._named(ask, asked)
            kind = "window" if named or ask.pick else ""
        if report is not None:
            report.heard(text, "pc", started, known=bool(kind))
        if kind == "glide":
            return await self._glide_heard(ask, started)
        if kind:
            await self._end_glide()
        if kind == "nudge":
            return await self._nudge_heard(ask, started)
        if self.offline:
            await s.emit("live.transcript", role="user", text=text[-400:], final=True)
            if not kind:
                return await self._offline_command(text)
        if kind == "tab":
            return await self._tab_heard(ask, started)
        if kind == "everyday":
            return await self._everyday_heard(ask, started)
        if kind == "jump":
            return await self._jump_heard(ask, started)
        if kind == "window":
            return await self._window_heard(ask, named, started)
        if kind == "shot":
            async with self.act_lock:
                if self._last_shot > started:
                    return  # the model was quicker
                self._ear_did = s.clock.now()
                with s.live_turn() as held:
                    status = await self._screenshot(ask) if held else "busy: another action is running"
            ok = not act_failed(status)
            self._ear_did = s.clock.now()
            self._log_here("live_shot", ok, "ear", started, part=False)
            await s.emit("say", text=SHOT_SAVED if ok else ear_says(status))
            return
        if kind == "scroll":
            return await self._scroll_heard(ask, started)
        if kind == "desktop":
            async with self.act_lock:
                if self._last_desktop >= started:
                    return  # the model was quicker
                self._ear_did = s.clock.now()
                with s.live_turn() as held:
                    status = await self._desktop(ask) if held else "busy: another action is running"
            self._ear_did = s.clock.now()  # done or not, the model has no better way
            self._log_here("live_desktop", not act_failed(status), "ear", started)
            if act_failed(status):
                await s.emit("say", text=ear_says(status))
            return
        if not kind:
            if await self._control_heard(text, started):
                return
            # Not a command here, or heard wrong: that it was heard, not the words.
            self._unused = (was, started)
            return self._log_here("live_unused", True, "ear", started, words=len(text.split()))
        async with self.act_lock:
            shown = self.board
            if shown is not None and (shown.read_at if ask.kind == "pick" else shown.shown_at) > started:
                return  # the model was quicker
            if shown is None and ask.kind == "pick" and self._model_picked[1] == ask.n:
                if self._model_picked[0] >= started:
                    return  # the same, on the numbers that stay
            self._ear_did = s.clock.now()
            with s.live_turn() as held:
                status = await self._number(ask, heard=True) if held else "busy: another action is running"
        ok = not act_failed(status)
        self._ear_did = s.clock.now()
        self._log_number(ask, "ear", status, started)
        if not ok and not (self.board and self.board.confirm):
            self._ear_did = None  # heard wrong, perhaps: the model may do it
            await s.emit("say", text=ear_says(status))

    async def _scroll_heard(self, ask: scroll.Ask, started: float) -> None:
        s = self.s
        async with self.act_lock:
            # The model may still be measuring a scroll when local
            # recognition finishes. Check the result after it lets go.
            if self._model_scrolled >= started:
                return
            self._ear_did = s.clock.now()
            with s.live_turn() as held:
                status = await self._scroll(ask, "ear", started) if held else "busy: another action is running"
        self._ear_did, self._ear_status = s.clock.now(), status
        if act_failed(status):
            self._ear_did = None
            await s.emit("say", text=ear_says(status))
        elif "nothing more" in status:
            await s.emit("say", text="That is the top" if ask.way == "up" else "That is the end")

    # ---------------------------------------------------- what is said how here
    async def _lesson_heard(self, text: str) -> bool:
        """ "Learn my voice" and the answers to it."""
        s = self.s
        now, asks = s.clock.now(), learned.command(text)
        if self.lesson is not None and self.lesson.late(now):
            self.lesson = None
        if self.lesson is None and asks is None:
            return False
        self._ear_did = now  # what is said in a lesson is not to be done
        if asks == "forget":
            self.lesson = None
            self.learned.forget()
            if isinstance(self.ear, Ear) and self.ear.commands is not None:
                self.ear.commands.clear()
            says = "Forgotten"
        elif asks == "learn":
            says = await self._begin_lesson()
        else:
            says = self.lesson.heard(text, now)
            if self.lesson.over:
                self.lesson = None
        await s.emit("say", text=says)
        return True

    async def _begin_lesson(self) -> str:
        await self._end_glide()
        await self.hide_numbers()
        self.lesson = learned.Lesson(self.learned, self.s.clock.now())
        return self.lesson.ask()

    def _notice(self, phrase: str) -> None:
        """The model did a command that was heard here just now and not
        understood."""
        said, self._unused = self._unused, None
        if said is not None and self.ear is not None and self.ear.started_t == said[1]:
            if self.s.clock.now() - said[1] < NOTICE_S:
                self.learned.noticed(said[0], phrase)

    def _overtaken(self, started: float) -> bool:
        """A browser lookup can finish after another action or new speech."""
        acted = self.last_act_t is not None and self.last_act_t >= started
        return acted or self._spoken_over(started)

    def _spoken_over(self, started: float) -> bool:
        return self.closed or self.heard_stop or (self.ear is not None and self.ear.started_t > started)

    def _drop_preview(self) -> None:
        if self._preview is not None:
            self._preview.task.cancel()
            self._preview = None

    def _voice_context(self) -> tuple:
        s = self.s
        return (
            s.ring.changes,
            s.target_app,
            s.state.get("frontmost_app"),
            self.last_act_t,
            getattr(s, "_frame_generation", 0),
        )

    def _prepare_voice(self, text: str, started: float) -> None:
        """Overlap one read with the remaining quiet. No model, press or
        confirmation here. Never queue work behind a known slow page."""
        if (
            self.s.platform != "windows"
            or self._overtaken(started)
            or self.act_lock.locked()
            or self.lesson is not None
            or self.board is not None
            or self.glide is not None
            or self._page_read_s > SLOW_PAGE_S
            or self._ready is not None
            and not self._ready.task.done()
        ):
            return
        ask = tabs.command(text)
        key: object
        if ask and ask.keys in {"ctrl+f", "alt+left", "alt+right"}:
            key = ask
            read = self._in_browser
        else:
            req = self._control_request(text)
            if not req or self.offline:
                return
            key = req
            read = lambda: self.resolver.control_query(req)  # noqa: E731
        if self._preview is not None:
            if self._preview.key == key and self._preview.started == started:
                return
            self._drop_preview()

        async def lookup():
            try:
                async with asyncio.timeout(web_targets.SHORTCUT_TIMEOUT_S):
                    return await read()
            except Exception:
                return None

        self._preview = _Preview(started, self.s.clock.now(), self._voice_context(), key, asyncio.create_task(lookup()))

    async def _prepared(self, key, started: float):
        p = self._preview
        if p is None or p.key != key or p.started != started:
            return None
        # Transfer the read to the current command. Cancelled requests cannot
        # leave a table behind for the next utterance.
        self._preview = None
        result = await p.task
        if (
            self._overtaken(started)
            or self.s.clock.now() - p.at > web_targets.SHORTCUT_TIMEOUT_S
            or self._voice_context() != p.context
            or self.s.frame_hold()
        ):
            return None
        return result

    def _control_request(self, text: str):
        """Only an explicit, unqualified button or link with one exact
        native match. No coordinates, fuzzy matching, or retry on failure."""
        query = getattr(self.resolver, "control_query", None)
        if query is None or self.s.platform != "windows" or self.board is not None or self.glide is not None:
            return None
        req = web_targets.request(text)
        if not req or not req.role or req.scope or req.x_only or req.label == "like" or risky(req.label):
            return None
        return req

    async def _control_heard(self, text: str, started: float) -> bool:
        req = self._control_request(text)
        if not req or self.act_lock.locked() or self._overtaken(started):
            return False
        try:
            async with asyncio.timeout(web_targets.SHORTCUT_TIMEOUT_S):
                target = await self._prepared(req, started) or await self._control_named(req)
        except (web_targets.NoDocument, TimeoutError):
            return False
        except instant.InstantError:
            target = None  # not in view: further along the page, perhaps
            if self._reach() is None:
                return False
        holds = lambda t: (  # noqa: E731
            (el := t.table.elements[t.number]).get("dialog") or el.get("layer") or unsaid(el, "") is not None
        )
        if target is not None and holds(target):
            return False
        s = self.s
        async with self.act_lock:
            if self._overtaken(started) or self.board is not None or self.glide is not None:
                return False
            with s.live_turn() as held:
                if not held:
                    return False
                if target is None:
                    asked = f"{req.label} {req.role}"
                    if await self.resolver.find(asked, names_only=True) is not None:
                        return False  # "Subscribe now" is in view: the model sees if it is meant
                    f = await self.resolver.reach(asked, self._scroll_to)
                    target = f and await self._bound(req)
                    if target is None or holds(target) or self._spoken_over(started):
                        return False  # the model sees the page as it is now
                self._ear_did = s.clock.now()
                out = await s.live_act([target.line], control=target)
            status = out[-1] if out else "no result"
            self._ear_did = self.last_act_t = s.clock.now()
            self._leaves_mouse()
            self.denials += act_denied(status)
            self._clicked = self._spoken()
        self._log_here("live_click", not act_failed(status), "ear", started, how="control")
        if act_failed(status):
            await s.emit("say", text=ear_says(status))
        return True

    async def _bound(self, req: web_targets.Request) -> web_targets.Target | None:
        with contextlib.suppress(instant.InstantError):
            return await self.resolver.control_query(req)
        return None

    async def _control_named(self, req: web_targets.Request) -> web_targets.Target:
        """The control of that name, or the only one it can be if the name
        was heard a little wrong: "seddings" for Settings."""
        try:
            return await self.resolver.control_query(req)
        except web_targets.NoDocument:
            raise
        except instant.InstantError:
            query = getattr(self.resolver, "ax_query", None)
            if req.scope or req.label == "like" or query is None:
                raise
            rows = [r for r in await query() or [] if role_of(r) in BUTTON_ROLES]
            names = [web_targets.name(r) for r in rows]
            heard = None if req.label in names else misheard.only(req.label, names)
            # Twice on the page: which one is not for a guess to say.
            if heard is None or names.count(heard) != 1:
                raise
            return await self.resolver.control_query(replace(req, label=heard))

    async def _in_browser(self) -> bool:
        """The client does not name the app in front (privacy.rs): its controls
        say what it is."""
        query = getattr(self.resolver, "ax_query", None)
        app = self.s.target_app or self.s.state.get("frontmost_app")
        if app and not instant.is_browser(app):
            return False
        with contextlib.suppress(Exception):
            async with asyncio.timeout(None if self.offline else web_targets.SHORTCUT_TIMEOUT_S):
                return query is not None and looks_like_browser(await query() or [])
        return False

    async def _tab_heard(self, ask: tabs.Ask, started: float) -> None:
        s = self.s
        async with self.act_lock:
            # A tab is closed once, whoever is first: looked at with the lock held.
            if self._overtaken(started):
                return
            self._ear_did = s.clock.now()
            await self.hide_numbers()
            with s.live_turn() as held:
                out = await s.live_act([ask.line]) if held else ["busy: another action is running"]
            status = out[-1] if out else "no result"
            self._ear_did = self.last_act_t = self._moved_t = s.clock.now()
        self._log_here("live_tab", not act_failed(status), "ear", started, kind=ask.kind)
        if act_failed(status):
            await s.emit("say", text=ear_says(status))

    async def _everyday_heard(self, ask: everyday.Ask, started: float) -> None:
        s = self.s
        if ask.name and await self._shows(ask.name):
            return  # a button or link of that name: the model sees which is meant
        async with self.act_lock:
            if self._overtaken(started):
                return
            self._ear_did = s.clock.now()
            await self.hide_numbers()
            with s.live_turn() as held:
                status = await self._everyday(ask) if held else "busy: another action is running"
            self._ear_did = self.last_act_t = self._moved_t = s.clock.now()
        ok = not act_failed(status)
        self._log_here("live_everyday", ok, "ear", started, kind=ask.kind)
        if not ok and ask.name:
            self._ear_did = None  # no app by that name: a website or something on the page, perhaps
        elif not ok:
            await s.emit("say", text=ear_says(status))

    async def _everyday(self, ask: everyday.Ask) -> str:
        """The caller holds the acting turn."""
        if ask.lines:
            out = await self.s.live_act(ask.lines)
            return next((o for o in out if act_failed(o)), out[-1] if out else "no result")
        if (why := self.s.frame_hold()) is not None:
            return f"{ask.kind} (error: {why})"
        hand = self.hand or everyday.hand()
        if hand is None:
            return f"{ask.kind} (error: this works on Windows only)"
        try:
            if ask.by_media:
                await asyncio.to_thread(hand.media, everyday._MEDIA_KEYS[ask.kind])
            elif not await asyncio.to_thread(hand.window, ask.kind):
                return f"{ask.kind} (error: this window could not be changed)"
        except OSError:
            return f"{ask.kind} (error: Windows did not take it)"
        return f"{ask.kind} (ok)"

    async def _tabs(self) -> list[windows.Open]:
        """The tabs of the browser in front, not those a page has."""
        query = getattr(self.resolver, "ax_query", None)
        rows: list[dict] = []
        with contextlib.suppress(Exception):
            async with asyncio.timeout(web_targets.SHORTCUT_TIMEOUT_S):
                rows = (await query() or []) if query is not None else []
        if not looks_like_browser(rows):
            return []
        own = outside_page(rows, [])
        return [
            windows.Open(visible_name(r), row=r, at=click_point(r, rows))
            for r in rows
            if id(r) in own and role_of(r) == "AXTab" and visible_name(r)
        ]

    async def _named(self, ask: windows.Ask, asked: windows.Which | None = None) -> list[windows.Open]:
        """The windows and tabs `ask` can mean. An answer to "which one?" gets
        that one, if they are all still there."""
        if ask.pick:
            if asked is None:
                return []
            now = await self._named(asked.ask)
            same = [(o.handle, o.title) for o in now] == [(o.handle, o.title) for o in asked.of]
            return [now[ask.pick - 1]] if same else []
        hand = self.window_hand or windows.hand()
        listed: list[windows.Open] = []
        if hand is not None and not (ask.close and ask.what == "tab"):
            with contextlib.suppress(OSError):
                listed = await asyncio.to_thread(hand.windows)
        found = windows.find(ask, listed, [] if ask.what == "window" else await self._tabs())
        if found and not (ask.what or ask.close) and not any(windows.fits(ask.name, o.program) for o in found):
            if found[0].row is None and await self._shows(ask.name):
                return []  # a button of that name: the model sees which is meant
        return found

    async def _window_heard(self, ask: windows.Ask, found: list[windows.Open], started: float) -> None:
        s = self.s
        async with self.act_lock:
            if self._overtaken(started):
                return
            self._ear_did = s.clock.now()
            await self.hide_numbers()
            if len(found) > 1:
                if len(found) <= windows.MOST:
                    self._which = windows.Which(s.clock.now(), ask, found)
                self._log_here("live_window", True, "ear", started, kind="asked")
                return await s.emit("say", text=windows.question(ask, found))
            with s.live_turn() as held:
                if not held:
                    status = "busy: another action is running"
                elif not found:
                    status = f"{WINDOW} (error: those windows have changed, say the name again)"
                else:
                    status = await self._window(ask, found[0])
            self._ear_did = self.last_act_t = self._moved_t = s.clock.now()
        ok = not act_failed(status)
        self._log_here("live_window", ok, "ear", started, kind="close" if ask.close else "switch")
        if not ok:
            await s.emit("say", text=ear_says(status))

    async def _window(self, ask: windows.Ask, to: windows.Open) -> str:
        """Go to a window or tab, or close it. The caller holds the acting
        turn. Closing follows the safety check: with Never ask it is done at
        once, otherwise the shortcut that closes asks first (safety/gate.py),
        with what it closes in front."""
        s, direct = self.s, self._never_asks()
        if (why := s.frame_hold()) is not None:
            return f"{WINDOW} (error: {why})"
        if to.row is not None:
            at = f"click {to.at[0]} {to.at[1]}"
            lines = [at] if not ask.close else [f"{at} middle"] if direct else [at, "press ctrl+w"]
            before = [t.title for t in await self._tabs()].count(to.title) if ask.close else 0
            for line in lines:
                out = await s.live_act([line])
                if not out or act_failed(out[-1]):
                    return out[-1] if out else "no result"
            self._leaves_mouse()
            for _ in range(8 if ask.close else 0):
                if [t.title for t in await self._tabs()].count(to.title) < before:
                    break
                await asyncio.sleep(0.15)
            else:
                if ask.close:
                    return f"{WINDOW} (error: that tab is still open, it may be asking you something)"
            return f"{WINDOW} (ok)"
        hand = self.window_hand or windows.hand()
        if hand is None:
            return f"{WINDOW} (error: this works on Windows only)"
        try:
            if not await asyncio.to_thread(hand.show, to.handle):
                return f"{WINDOW} (error: Windows kept another window in front)"
            if not ask.close:
                return f"{WINDOW} (ok)"
            if direct:
                await asyncio.to_thread(hand.close, to.handle)
            else:
                out = await s.live_act(["press alt+f4"])
                if not out or act_failed(out[-1]):
                    return out[-1] if out else "no result"
            if not await asyncio.to_thread(hand.closed, to.handle):
                return f"{WINDOW} (error: that window is still open, it may be asking you something)"
        except OSError:
            return f"{WINDOW} (error: Windows did not take it)"
        return f"{WINDOW} (ok)"

    async def _window_line(self, ask: windows.Ask) -> str:
        """The model's line. It is not told the titles of what is behind."""
        found = await self._named(ask)
        if len(found) != 1:
            why = f"{len(found)} open ones fit; ask the user which" if found else "nothing open has that name"
            return f"switch to {quote(ask.name)} (error: {why})"
        await self.hide_numbers()
        status = await self._window(ask, found[0])
        self.last_act_t = self._moved_t = self.s.clock.now()
        return status.replace(WINDOW, f"switch to {quote(ask.name)}", 1)

    async def _jump_heard(self, ask: jump.Ask, started: float) -> None:
        s = self.s
        async with self.act_lock:
            if self._overtaken(started):
                return
            self._ear_did = s.clock.now()
            with s.live_turn() as held:
                status = await self._jump(ask) if held else "busy: another action is running"
        ok = not act_failed(status)
        # Words that are not on this page: the model may see what is meant.
        self._ear_did = s.clock.now() if ok else None
        self._log_here("live_jump", ok, "ear", started)

    async def _jump(self, ask: jump.Ask) -> str:
        """Scroll the page to words on it. The caller holds the acting turn."""
        s, line, last = self.s, f"jump {quote(ask.words)}", self._jumped
        if (why := s.frame_hold()) is not None:
            return f"{line} (error: {why})"
        again = last is not None and last[1] == ask.words and s.clock.now() - last[0] < jump.AGAIN_S
        await self.hide_numbers()
        at = await s.reveal_text(ask.words, last[2] + 1 if again else 1)
        if at is None:
            return f"{line} (error: this page cannot be read that way; use the browser's find, or scroll)"
        if at == 0:
            return f"{line} (error: those words are not on this page; read them off the page, or scroll)"
        now = self.last_act_t = self._moved_t = s.clock.now()
        self._jumped = (now, ask.words, at)
        return f"{line} (ok{f', place {at}' if at > 1 else ''})"

    async def _shows(self, name: str) -> bool:
        """Something that can be clicked on the screen has exactly this name."""
        query = getattr(self.resolver, "ax_query", None)
        if query is None or "://" in name:
            return False
        with contextlib.suppress(Exception):
            async with asyncio.timeout(web_targets.SHORTCUT_TIMEOUT_S):
                want = web_targets.clean(name)
                return any(web_targets.name(r) == want for r in await query() or [] if role_of(r) in BUTTON_ROLES)
        return False

    async def _nudge_heard(self, ask: cursor.Ask | cursor.Click, started: float) -> None:
        s = self.s
        if self.offline:
            await s.emit("live.transcript", role="user", text=self._ear_text[-400:], final=True)
        click = isinstance(ask, cursor.Click)
        # The model was quicker. It may have clicked what is there by its name.
        async with self.act_lock:
            if self._model_moved >= started or click and self.last_act_t is not None and self.last_act_t >= started:
                return
            self._ear_did = s.clock.now()
            with s.live_turn() as held:
                status = await self._cursor(ask) if held else "busy: another action is running"
        self._ear_did = s.clock.now()  # done or not, the model has no better way
        self._log_mouse(ask, not act_failed(status), "ear", started)
        if act_failed(status) and not (self.board and self.board.confirm):
            await s.emit("say", text=ear_says(status))

    def _log_mouse(self, ask: cursor.Ask | cursor.Click, ok: bool, by: str, started: float | None = None) -> None:
        click = isinstance(ask, cursor.Click)
        self._log_here(
            "live_click" if click else "live_cursor",
            ok,
            by,
            started,
            how=ask.verb if click else "drag" if ask.drag else ask.size,
        )

    def _log_number(self, cmd: numbers.Command, by: str, status: str, started: float | None = None) -> None:
        why = {"fail": fail_kind(status)} if act_failed(status) else {}
        if by in ("model", "words") and not why and cmd.kind in NUMBER_PHRASES:
            self._notice(NUMBER_PHRASES[cmd.kind])
        self._log_here(
            "live_number", not why, by, started, kind=cmd.kind, **why, **({"how": self._snapped} if cmd.part else {})
        )

    def _log_here(self, event: str, ok: bool, by: str, started: float | None, **fields) -> None:
        tel = getattr(self.s, "telemetry", None)
        if tel is not None:
            ms = {} if started is None else {"after_start_ms": round((self.s.clock.now() - started) * 1000)}
            tel.event(event, by=by, ok=ok, **fields, **ms)

    def _ear_was_first(self) -> bool:
        """The user's last words were done here already: the model's call for
        them comes a second later and must not act again."""
        t = self._ear_did
        if t is None or self.ear is None or later.NOW.get():
            return False
        if self.lesson is not None and not self.lesson.late(self.s.clock.now()):
            return True  # said to be learned, not to be done
        return self.ear.started_t <= t and self.s.clock.now() - t < EAR_FIRST_S

    async def _offline_command(self, text: str) -> None:
        """No model: an instant command, or a control by its name."""
        s, frame = self.s, self.s.ring.newest()
        if frame is None:
            return
        front = s.state.get("frontmost_app")
        try:
            intent = instant.match(
                text,
                last_scroll=s.last_scroll,
                now=s.clock.now(),
                platform=s.platform,
                app=s.target_app or (front if isinstance(front, str) else None),
            )
            lines = instant.plan(intent, frame.width, frame.height) if intent is not None else None
        except instant.InstantError as exc:
            return await s.emit("say", text=str(exc)[:300])
        if lines is None:
            m = OFFLINE_CLICK.match(text.strip().rstrip(".!?"))
            if m is None:
                return await s.emit("say", text=OFFLINE_ONLY)
            lines = [f'click @"{m[1]}"']
            self._heard = text
        self._last_act = None
        await self._end_glide()
        out = await self.tool_act(lines) if lines[0].startswith("click @") else await self._run_plain(lines)
        if not out.get("ok"):
            await s.emit("say", text=ear_says(str(out.get("error") or "")))

    async def _run_plain(self, lines: list[str]) -> dict:
        async with self.act_lock:
            with self.s.live_turn() as held:
                out = await self.s.live_act(lines) if held else ["busy: another action is running"]
        failed = next((o for o in out if act_failed(o)), None)
        return {"ok": failed is None, "error": failed}

    # ---------------------------------------------------------------- guardrail
    def _never_asks(self) -> bool:
        return getattr(self.s, "safety_check", "") == "never_ask"

    def _words_said(self) -> str:
        now = self.s.clock.now()
        self._said = [(t, w) for t, w in self._said if now - t <= SAID_S]
        return "\n".join(
            [*(w.strip() for _, w in self._said), self._heard.strip(), self._ear_text.strip(), self.later.words]
        )

    async def _unsaid(self, check) -> str | None:
        """`check(words said)`, waiting a little: the transcript of what the
        user just said can arrive after the model has acted on it."""
        await self._wait_for_words(lambda: check(self._words_said()) is None)
        return check(self._words_said())

    async def _guard_click(self, f: Found) -> str | None:
        """Never ask: why this click must wait for the user's word, or None."""
        if not self._never_asks():
            return None
        el = f.element or (f.control.table.elements[f.control.number] if f.control is not None else None)
        what = await self._unsaid(lambda said: unsaid(el, said))
        if what is None:
            if el is not None and unsaid(el, "") is not None:
                self._said.clear()  # "delete it" is said for one thing
            return None
        self._to_show = [(replace(f, element=el, control=None), "")] if self._numbers_ok() else []
        self._must_say = True
        ask = "A 1 shows on it now: ask the user to say one, or no" if self._to_show else "Ask the user"
        return f"{what!r} was not clicked: it cannot be undone and the user has not said so. {ask}."

    async def _guard_key(self, line: str) -> str | None:
        if not self._never_asks() or not (keys := pressed_keys([line])):
            return None
        focus = None
        if keys[0] in ("enter", "return"):
            with contextlib.suppress(Exception):
                focus = self.s.brain().client_focus()
        what = await self._unsaid(lambda said: unsaid_key(keys[0], said, focus))
        if what is None:
            return None
        return f"{line!r} was not pressed: it would {what}, and the user has not said so. Ask them to say {what!r}."

    async def _nearby(self, x: int, y: int) -> str:
        """The named controls closest to a point Live gave as coordinates, so
        its retry names one (`click @"Mark as unread"`) instead of guessing
        again. Goes to the model only, never to the run log."""
        query = getattr(self.resolver, "ax_query", None)
        if query is None:
            return ""
        try:
            cands = await query()
        except Exception:
            return ""
        named = []
        for c in cands or []:
            name = next((str(c[k]) for k in ("title", "label", "placeholder") if c.get(k)), "").strip()
            if not name or len(name) > 60 or c.get("w", 0) <= 0 or c.get("h", 0) <= 0:
                continue
            cx, cy = c.get("x", 0) + c.get("w", 0) / 2, c.get("y", 0) + c.get("h", 0) / 2
            inside = c.get("x", 0) <= x <= c.get("x", 0) + c.get("w", 0) and c.get("y", 0) <= y <= c.get(
                "y", 0
            ) + c.get("h", 0)
            named.append((0 if inside else 1, (cx - x) ** 2 + (cy - y) ** 2, name))
        names = list(dict.fromkeys(n for *_, n in sorted(named)))[:3]
        if not names:
            return ""
        return " Controls near that point: " + ", ".join(f'@"{n}"' for n in names) + "."

    async def _browser_keys(self, batch: tuple[str, ...]) -> tuple[str, ...] | str:
        """Browser keys for what a browser does better by key, only when the
        screen is a browser (an address field and a page in its controls):
        a click on the new-tab button becomes its key (the button is small and
        sits next to extension buttons named anything), and `select "text"`
        becomes Find (Ctrl+F, the text, Esc), which leaves the match
        selected. A double-click selects one word, at the centre of the
        text's box, which for text that wraps is often another word (21 Dec
        2026: "variable-rate mortgages" selected "4.85pc"). Returns an error
        for `select` when the screen is not a browser."""
        new_tab = {
            i
            for i, line in enumerate(batch)
            if (m := CLICK_TARGET.match(line.strip())) and NEW_TAB_TARGET.match(m.group(1).strip())
        }
        selects = {
            i: m.group(1) or m.group(2) for i, line in enumerate(batch) if (m := SELECT_TEXT.match(line.strip()))
        }
        if self._drags_text():
            selects = {}  # the line stays: `_select` drags over the words
        query = getattr(self.resolver, "ax_query", None)
        if not new_tab and not selects:
            return batch
        browser = False
        if query is not None:
            try:
                cands = await query()
            except Exception:
                cands = None
            browser = bool(cands) and looks_like_browser(cands)
        if selects and not browser:
            return SELECT_NOT_BROWSER
        if not browser:
            return batch
        out: list[str] = []
        for i, line in enumerate(batch):
            if i in new_tab:
                out.append(f"press {MOD_KEY}+t")
            elif i in selects:
                # The wait lets a focus report name the Find box before the
                # safety check reads what typed spaces would press (a report
                # counts 1.2 s after a key that may move focus).
                out += [
                    f"press {MOD_KEY}+f",
                    f"wait {FIND_OPEN_MS}",
                    f"type {quote(selects[i])}",
                    "wait 400",
                    "press escape",
                ]
            else:
                out.append(line)
        return tuple(out)

    def _drags_text(self) -> bool:
        can = getattr(self.s, "selects_text", None)
        return can is not None and can() is True

    async def _select(self, line: str, words: str, nth: int | None) -> str:
        """Select words on the page as the user does: press at the first
        letter, move to the last, let go. A page or an extension that offers
        something for a selection ("Ask AI") waits for that; the selection
        Find leaves shows none of it (22 Dec 2026). Returns the line's status."""
        s = self.s
        failed = lambda why: f"{line} (error: {why})"  # noqa: E731
        found = await s.text_spots(words, deselect=True)
        for wait in TEXT_READY_S:
            if found is not None:
                break
            # A browser starts to say where its text is when it is first asked.
            await asyncio.sleep(wait)
            found = await s.text_spots(words, deselect=True)
        if found is not None and not found[0]:
            # Not on the part that shows: Find scrolls to it.
            if (moved := await self._find_on_page(words)) is not None:
                return moved
            found = await s.text_spots(words)
            if found is not None and not found[0] and found[1]:
                # Find selected them and they cannot be placed: keep that.
                return f"{line} (ok, but with the browser's Find, not the mouse)"
            if found is not None and found[0]:
                found = await s.text_spots(words, deselect=True)
        if found is None:
            return failed("this app does not say where its text is; say what to click instead")
        spots = found[0]
        if not spots:
            return failed("those words are not on the page as written; read them off the screen again")
        if len(spots) > 1 and nth is None:
            return failed(
                f"those words show {len(spots)} times; add which one, top to bottom ({line} 2), or select more words"
            )
        if nth is not None and nth > len(spots):
            return failed(f"those words show only {len(spots)} times")
        first, last = spots[(nth or 1) - 1][0], spots[(nth or 1) - 1][-1]
        frame = s.ring.newest()
        if frame is None:
            return failed("no screen frame")
        fit = lambda x, y: (min(max(int(x), 0), frame.width - 1), min(max(int(y), 0), frame.height - 1))  # noqa: E731
        # Just inside the first letter's left edge and the last one's right.
        start = fit(first[0] + 1, first[1] + first[3] // 2)
        end = fit(last[0] + last[2] - 1, last[1] + last[3] // 2)
        # Or back, from beside the last letter: a press on a link drags the link.
        back = (*fit(last[0] + last[2] + 1, end[1]), *start)
        ways = await self._safe_drags(words, [(*start, *end), back])
        for again, drag in enumerate(ways):
            if again:
                # What the last selection popped up ("Ask AI") can lie over
                # these words and take the mouse. It has moved now.
                await s.text_spots(words, deselect=True)
            out = await s.live_act(["drag " + " ".join(map(str, drag))], text_drag=drag)
            status = out[-1] if out else "no result"
            if act_failed(status):
                return status
            for wait in SELECTED_WAIT_S:
                await asyncio.sleep(wait)
                now = await s.text_spots(words)
                if now is not None and now[1]:
                    return f"{line} (ok)"
        if len(spots) > 1:
            return failed("could not drag over that one")  # Find would select the first
        # Part of a link's text, a button: Find selects it, without the
        # mouse, so whatever waits for one does not show.
        if (stopped := await self._find_on_page(words)) is not None:
            return stopped
        now = await s.text_spots(words)
        if now is not None and now[1]:
            return f"{line} (ok, but with the browser's Find, not the mouse)"
        return failed("dragging over them selected something else (a link or a button, perhaps)")

    async def _safe_drags(self, words: str, ways: list[tuple]) -> list[tuple]:
        """The ways to drag that press nothing. A press on a link drags the
        link; down and up on one button is a click on it, and a page's words
        include its buttons' ("Delete"). None when the controls are unknown."""
        r = self.resolver
        terms = list(dict.fromkeys(resolve_words(words)))[:8]
        for wait in (0.25, 0.0):
            try:
                cands = await r.ax_search(terms) if terms and getattr(r, "ax_search", None) else await r.ax_query()
            except Exception:
                cands = None
            if cands is None:
                return []

            def on(roles: frozenset, x: int, y: int, rows=cands) -> dict | None:
                return next((c for c in rows if role_of(c) in roles and on_control(c, x, y)), None)

            safe = [w for w in ways if not on(PRESSED | {"AXLink"}, *w[:2]) and not on(PRESSED, *w[2:])]
            over = on(PRESSED, *ways[0][:2]) or on(PRESSED, *ways[0][2:])
            if safe or over is None or not wait:
                return safe
            # What the last selection popped up may go now that it is dropped.
            await asyncio.sleep(wait)
        return []

    async def _find_on_page(self, words: str) -> str | None:
        """Scroll to words with the browser's Find. None when it ran."""
        try:
            cands = await self.resolver.ax_query()
        except Exception:
            cands = None
        if not cands or not looks_like_browser(cands):
            return None  # nothing to scroll with: the caller looks once more
        for key in (
            f"press {MOD_KEY}+f",
            f"wait {FIND_OPEN_MS}",
            f"type {quote(words)}",
            "wait 400",
            "press escape",
            "wait 150",
        ):
            out = await self.s.live_act([key])
            status = out[-1] if out else "no result"
            if act_failed(status):
                return status
        self._moved_t = self.s.clock.now()
        return None

    def _page_scroll(self, line: str) -> str | None:
        """`scroll down 2` -> a scroll at the middle of the newest frame."""
        m = PAGE_SCROLL.match(line)
        if not m:
            return None
        frame = self.s.ring.newest()
        if frame is None:
            return None
        steps = max(1, min(int(m.group(2) or 1), PAGE_SCROLL_MAX_STEPS))
        px = steps * self._scroll_px
        dx, dy = {"up": (0, -px), "down": (0, px), "left": (-px, 0), "right": (px, 0)}[m.group(1).lower()]
        return f"scroll {frame.width // 2} {frame.height // 2} {dx} {dy}"

    @staticmethod
    def _as_places(line: str):
        """The line as it will be parsed, with a place for each name."""
        m = _VERB.match(line)
        verb = VERB_ALIASES.get(m.group(1).lower(), m.group(1).lower()) if m else ""
        return parse_line(REF.sub("1 1", line), width=10**6, height=10**6) if verb in REF_VERBS else None

    def _one_click_done(self, batch: tuple[str, ...]) -> bool:
        """The model clicks again, and the user asked for one click."""
        if self._clicked != self._spoken() or not any(_verb_of(line) in CLICK_VERBS for line in batch):
            return False
        words = (self._ear_text.strip() or self._heard.strip()).rstrip(".!?")
        m = ONE_CLICK.fullmatch(words)
        return bool(m and len(words.split()) <= ONE_CLICK_WORDS and not SEVERAL.search(m["what"]))

    async def _resolve_line(self, line: str) -> tuple[str | web_targets.Target | None, str | None]:
        """Resolve a reference to a native web target or a command line."""
        if hasattr(self.s, "clear_live_targets"):
            self.s.clear_live_targets()  # names found for an earlier line no longer count
        page = self._page_scroll(line)
        if page is not None:
            return page, None
        line = click_words(line)
        # A line that cannot run is refused before its name is looked up, which
        # took 3 to 5 s twice on 25 Dec 2026.
        if REF.search(line) and isinstance(self._as_places(line), Rejected):
            if m := AFTER_NAME.match(line.strip()):
                name = m[2] if KIND_WORD.fullmatch(m[3]) else f"{m[2]} {m[3]}"
                line = f'{m[1]}@"{name}"'
            if isinstance(p := self._as_places(line), Rejected):
                return None, f"bad line {line!r}: {p.reason}"
        m_verb = _VERB.match(line)
        verb = VERB_ALIASES.get(m_verb.group(1).lower(), m_verb.group(1).lower()) if m_verb else ""
        resolved = line
        control = None
        matched = None
        found: set[tuple[int, int]] = set()  # points looked up for this line
        spoken = web_targets.request(self.user_text) if getattr(self.resolver, "control_query", None) else None
        if spoken and not spoken.scope and spoken.label != "like":
            # Just a name ("click subscribe"): the model, which sees the screen,
            # names it better than a transcript that comes in late and in pieces.
            spoken = None
        if verb in REF_VERBS and REF.search(resolved):
            parts: list[str] = []
            pos = 0
            target_at = len(line) - len(line[m_verb.end() :].lstrip())
            for m in REF.finditer(resolved):
                if verb == "point" and m.start() != target_at:
                    continue
                parts.append(resolved[pos : m.start()])
                desc = m.group(1) or m.group(2)
                if desc:
                    # The model sometimes drops a qualifier ("the second post")
                    # or supplies its own: then the user's words count.
                    asked = self.user_text if spoken and verb == "click" else desc
                    f = await self._find(asked, reach=verb in CLICK_VERBS)
                    if f is None and asked != desc and spoken.label != "like":
                        f = await self._find_named(asked, desc, spoken)
                    if f is None:
                        return None, self._not_found(asked) if asked == desc else self._not_found(
                            asked, f"could not find {desc!r} on screen"
                        )
                    self._ref(f)
                    if spoken and spoken.label != "like" and asked == self.user_text:
                        spoken = None  # found by the user's own words, its row included
                else:
                    f, err = await self._ref_now(m.group(3))
                    if f is None:
                        return None, err
                    if m.group(3) in self._offered and spoken and spoken.label != "like":
                        spoken = None  # listed for this very request, to pick from
                if verb in ("click", "double") and (why := await self._guard_click(f)):
                    return None, why
                found.add((f.x, f.y))
                if f.element is not None and hasattr(self.s, "note_live_target"):
                    # Read from the screen for this line: the safety check may name it.
                    self.s.note_live_target(f.x, f.y, f.element)
                if f.control is not None:
                    control = f.control
                matched = f.control.request if f.control else f.desktop_request
                parts.append(f"{f.x} {f.y}")
                pos = m.end()
            parts.append(resolved[pos:])
            resolved = "".join(parts)
        frame = self.s.ring.newest()
        p = parse_line(resolved, width=frame.width if frame else None, height=frame.height if frame else None)
        if isinstance(p, Rejected):
            return None, f"bad line {line!r}: {p.reason}"
        if p is None:
            return None, f"not a command: {line!r}"
        if spoken and p.verb == "click" and matched != spoken:
            return None, "The reference doesn't match the requested item. Ask which one."
        if control is not None:
            if p.verb == "point":
                return resolved, None
            if p.verb != "click" or p.args["button"] != "left" or p.args["count"] != 1:
                return None, "A named web control requires one left click."
            return control, None
        if p.verb in POINTER:
            pts = (
                [(p.args["x1"], p.args["y1"]), (p.args["x2"], p.args["y2"])]
                if p.verb == "drag"
                else [(p.args["x"], p.args["y"])]
            )
            for x, y in pts:
                near = (x, y) in found or await self._near_ref(x, y)
                if not near:
                    hint = await self._nearby(x, y)
                    return (
                        None,
                        f'{line!r}: name the target, not raw coordinates: click @"its name" (act finds it, no find first).{hint}',
                    )
        return resolved, None

    async def _later_lines(self, lines: list[str]) -> dict | None:
        """A batch with `wait for "words"` in it: what comes before is done
        now, and what follows once they show (later.py)."""
        at, wait = next(((i, w) for i, l in enumerate(lines) if (w := later.line(l))), (0, None))
        if wait is None:
            if [l.strip().lower() for l in lines] == ["stop waiting"]:
                was = self.later.stop_waiting()
                return {"ok": True, "done": ["stop waiting (ok)" if was else "stop waiting (ok, nothing was waiting)"]}
            return None
        if self._ear_was_first():
            return {"ok": True, "done": [], "note": EAR_DID}
        out = await self.tool_act(lines[:at]) if at else {"ok": True, "done": []}
        if not out.get("ok"):
            return out
        then = await self.later.begin(wait, lines[at + 1 :])
        return {**then, "done": out.get("done", [])}

    async def tool_act(self, lines: list[str] | str = ()) -> dict:
        lines = act_lines(lines)
        if not lines:
            return {"ok": False, "error": "no lines"}
        # Refuse an oversized batch before taking the turn or sending a line.
        # Running only its first lines and reporting success would make the
        # model retry the whole batch and repeat the part that already ran.
        if len(lines) > ACT_LINE_LIMIT:
            return {"ok": False, "done": [], "error": f"act accepts at most {ACT_LINE_LIMIT} lines. No lines ran."}

        # The checked batch, unchanged across awaits.
        def own(line: str) -> bool:
            if learned.command(line) == "learn" or cursor.click(line):
                return True
            return any(m.line(line) for m in (numbers, desktops, shot, cursor, windows))

        if (out := await self._later_lines(lines)) is not None:
            return out
        batch = tuple(line if own(line) else named_click(line) for line in lines)
        if (out := await self._glide_lines(batch)) is not None:
            return out
        done: list[str] = []
        denials = self.denials
        async with self.act_lock:
            if self.denials != denials:
                return {"ok": False, "done": done, "error": QUEUED_AFTER_DENY}
            if self._ear_was_first():
                return {"ok": True, "done": [], "note": EAR_DID}
            # Check after the queue and publish success before releasing the same
            # lock. Two overlapping requests must never both pass the check.
            one = None if KEEP_SCROLLING.search(self._heard) else _one_page_scroll(batch)
            if one:
                if self._scrolled:
                    return {"ok": True, "done": [], "repeat": True, "note": "Already scrolled once. Wait for the user."}
                batch = (one,)
            keyed = await self._browser_keys(batch)
            if isinstance(keyed, str):
                return {"ok": False, "done": done, "error": keyed}
            batch = keyed
            key = act_key({"lines": batch})
            if skipped := self._repeat(key):
                return skipped
            if self._one_click_done(batch):
                return {"ok": True, "done": [], "repeat": True, "note": CLICKED_ONCE}
            last, self._last_act = self._last_act, None  # a failure or cancellation must allow a retry
            self._scroll_px = LITTLE_SCROLL_PX if one and LITTLE_SCROLL.search(self._heard) else PAGE_SCROLL_STEP_PX
            # One turn for the whole batch: a typed request, an instant
            # command or a delegated task cannot start between two lines
            # (while the next target is looked up) and act in the middle.
            with self.s.live_turn() as held:
                if not held:
                    return {
                        "ok": False,
                        "done": done,
                        "error": "busy: another action is running (task stop to cancel it)",
                    }
                for line in batch:
                    if learned.command(line) == "learn" and self.ear is not None:
                        await self.s.emit("say", text=await self._begin_lesson())
                        done.append(f"{line} (ok, Glider asks for the words itself: say nothing)")
                        continue
                    if cmd := numbers.line(line):
                        cmd = await self._as_said(cmd)
                        status = await self._not_asked(cmd)
                        if status is not None:
                            done.append(status)
                            self._log_here("live_number", True, "model", None, kind=cmd.kind, kept=True)
                            continue
                        status = await self._number(cmd)
                        done.append(status)
                        self._log_number(cmd, "model", status)
                        if cmd.kind == "pick" and not act_failed(status):
                            self._model_picked = (self.s.clock.now(), cmd.n)
                        if act_failed(status):
                            return {"ok": False, "done": done, "error": status}
                        continue
                    if (to := jump.line(line)) and self.s.jumps():
                        status = await self._jump(to)
                        done.append(status)
                        self._log_here("live_jump", not act_failed(status), "model", None)
                        if act_failed(status):
                            return {"ok": False, "done": done, "error": status}
                        continue
                    if (to := windows.line(line)) and self.s.takes_shots():
                        status = await self._window_line(to)
                        done.append(status)
                        self._log_here("live_window", not act_failed(status), "model", None, kind="switch")
                        if act_failed(status):
                            return {"ok": False, "done": done, "error": status}
                        continue
                    if (ask := desktops.line(line)) and self.s.platform == "windows":
                        status = await self._desktop(ask)
                        self._last_desktop = self.s.clock.now()
                        done.append(status)
                        self._log_here("live_desktop", not act_failed(status), "model", None)
                        if act_failed(status):
                            return {"ok": False, "done": done, "error": status}
                        continue
                    if (snap := shot.line(line)) and self.s.platform == "windows":
                        status = await self._screenshot(snap)
                        self._last_shot = self.s.clock.now()
                        done.append(status)
                        ok = not act_failed(status)
                        self._log_here("live_shot", ok, "model", None, part=snap.end is not None)
                        if not ok:
                            return {"ok": False, "done": done, "error": status}
                        await self.s.emit("say", text=SHOT_SAVED)
                        continue
                    if nudge := cursor.click(line) or cursor.line(line):
                        status = await self._cursor(nudge)
                        self._model_moved = self.s.clock.now()
                        done.append(status)
                        self._log_mouse(nudge, not act_failed(status), "model")
                        if act_failed(status):
                            return {"ok": False, "done": done, "error": status}
                        continue
                    if (m := PAGE_SCROLL.match(line.strip())) and m[1].lower() in ("up", "down"):
                        little = self._scroll_px == LITTLE_SCROLL_PX
                        n = min(int(m[2] or 1), PAGE_SCROLL_MAX_STEPS)
                        page = bool(SCROLL_THE_PAGE.search(self._heard))
                        status = await self._scroll(scroll.Ask(m[1].lower(), n, little, page))
                        done.append(status)
                        if act_failed(status):
                            return {"ok": False, "done": done, "error": status}
                        continue
                    if m := RAW_SCROLL.match(line.strip()):
                        # A place on the page as pixels: the page it is.
                        status = await self._scroll(scroll.Ask("up" if m[1] else "down"))
                        done.append(status)
                        if act_failed(status):
                            return {"ok": False, "done": done, "error": status}
                        continue
                    if (m := PANEL_SCROLL.match(line.strip())) and not (m[5] and int(m[5])):
                        status = await self._scroll_panel(m)
                        done.append(status)
                        if act_failed(status):
                            return {"ok": False, "done": done, "error": status}
                        continue
                    if why := await self._guard_key(line):
                        if not done:
                            self._last_act = last
                        return {"ok": False, "done": done, "error": why}
                    if (m := SELECT_TEXT.match(line.strip())) and self._drags_text():
                        status = await self._select(
                            line.strip(), m.group(1) or m.group(2), int(m.group(3) or 0) or None
                        )
                        done.append(status)
                        self.last_act_t = self.s.clock.now()
                        if act_failed(status):
                            self.denials += act_denied(status)
                            return {"ok": False, "done": done, "error": status}
                        continue
                    resolved, err = await self._resolve_line(line.strip())
                    if err:
                        if not done:
                            # Nothing ran, so the act before it is still the last one: Ctrl+W, a
                            # line that is refused, and Ctrl+W again would close a second tab.
                            self._last_act = last
                        await self._show_offered()
                        return {"ok": False, "done": done, "error": err}
                    if self.board is not None and not line.lower().startswith("wait"):
                        await self.hide_numbers()
                    if isinstance(resolved, web_targets.Target):
                        out = await self.s.live_act([resolved.line], control=resolved)
                    else:
                        out = await self.s.live_act([resolved])
                    status = out[-1] if out else "no result"
                    done.append(status)
                    self.last_act_t = self.s.clock.now()
                    if isinstance(resolved, web_targets.Target) or _verb_of(resolved) in POINTER:
                        self._leaves_mouse(asked=_verb_of(line) == "move")
                    if isinstance(resolved, str) and resolved.split(maxsplit=1)[0] in ("scroll", "press"):
                        self._moved_t = self.last_act_t
                    if act_failed(status):
                        if act_denied(status):
                            self.denials += 1
                        return {"ok": False, "done": done, "error": status}
            if one:
                self._scrolled = True
                self._scroll_px = PAGE_SCROLL_STEP_PX
            if any(_verb_of(line) in CLICK_VERBS for line in batch):
                self._clicked = self._spoken()
            if any(line.split(maxsplit=1)[0] not in ("scroll", "wait") for line in key):
                self._last_act = _LastAct(key, self.s.clock.now())
            return {"ok": True, "done": done}

    async def tool_draw(self, lines: list[str] | str = ()) -> dict:
        """Draw lines only (draw.py), through the same path as act: the brain's
        draw limits, the client's checks. @"target" becomes its centre."""
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        if not lines:
            return {"ok": False, "error": "no lines"}
        frame = self.s.ring.newest()
        ready: list[str] = []
        for line in lines[:12]:
            line = line.strip()
            while m := REF.search(line):
                desc = m.group(1) or m.group(2)
                if desc:
                    f, err = await self._find(desc), None
                else:
                    f, err = await self._ref_now(m.group(3))
                if f is None:
                    return {"ok": False, "error": err or self._not_found(desc)}
                if desc:
                    self._ref(f)
                line = line[: m.start()] + f"{f.x} {f.y}" + line[m.end() :]
            p = parse_line(line, width=frame.width if frame else None, height=frame.height if frame else None)
            if not isinstance(p, Command) or p.verb not in draw.ALL_DRAW_VERBS:
                reason = p.reason if isinstance(p, Rejected) else "not a draw line"
                return {"ok": False, "error": f"{line!r}: {reason}"}
            ready.append(p.raw)
        denials = self.denials
        async with self.act_lock:
            if self.denials != denials:
                return {"ok": False, "done": [], "error": QUEUED_AFTER_DENY}
            out = await self.s.live_act(ready)
            if any(act_denied(o) for o in out):
                self.denials += 1
        failed = any(o.startswith("busy") or "denied" in o or "error" in o or "not drawn" in o for o in out)
        return {"ok": not failed, "done": out}

    async def tool_check(self, question: str = "") -> dict:
        if self.last_act_t is not None:
            # look at a frame taken after the last action
            await self.s.ring.wait_for(lambda f: f.t > self.last_act_t + 0.15, timeout=1.2)
        frame = self.s.ring.newest()
        if frame is None:
            return {"ok": False, "error": "no screen frame"}
        q = Question(name="check", kind="predicate", instructions=question or "Is the task done?")
        async with asyncio.timeout(8):
            answers = await self.decider.decide([q], images=[frame])
        self.metrics.decisions += 1
        p = answers[0].probability if answers else None
        if p is None:
            return {"ok": False, "error": "no answer"}
        return {"ok": True, "answer": "yes" if p >= 0.5 else "no", "probability": round(p, 2)}

    async def tool_say(self, text: str = "") -> dict:
        if self._ear_was_first():
            return {"ok": True, "note": EAR_DID}
        await self.s.emit("say", text=text[:300])
        return {"ok": True}

    async def tool_task(self, op: str = "status", text: str = "") -> dict:
        s = self.s
        if op == "delegate":
            if self._ear_was_first():
                return {"ok": True, "note": EAR_DID}
            if not text.strip():
                return {"ok": False, "error": "delegate needs text"}
            try:
                # The live model wrote this text: never a user task for memory.
                t = await s.start(text, user=False)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            watcher = asyncio.create_task(self._watch_delegate(t["task_id"]))
            self.tasks.add(watcher)
            watcher.add_done_callback(self.tasks.discard)
            return {
                "ok": True,
                "task_id": t["task_id"],
                "state": t["state"],
                "note": "the planner is working; you will get a note when it ends",
            }
        if op == "add":
            t = s.tasks.add(text)
            await s.publish_tasks()
            return {"ok": True, "task_id": t.id}
        if op == "stop":
            await s.stop()
            return {"ok": True}
        return {"ok": True, "tasks": [s.describe(t) for t in s.tasks.recent(8)]}

    async def _watch_delegate(self, task_id: int) -> None:
        job = self.s.job
        if job is not None:
            await asyncio.gather(job, return_exceptions=True)
        d = self.s.describe(self.s.tasks.get(task_id))
        note = (d.get("notes") or [""])[-1]
        await self.backend.send_text(f"[Glider note] Delegated task #{task_id} ended ({d['state']}): {note}"[:500])

    # ----------------------------------------------------------------- report
    def summary(self) -> dict[str, Any]:
        m = self.metrics
        mins = max(1e-6, (self.s.clock.now() - m.started_t) / 60)
        return {
            "provider": self.backend.name,
            "frames_sent": m.frames_sent,
            "frames_per_min": round(m.frames_sent / mins, 1),
            "crops_sent": m.crops_sent,
            "audio_s": round(m.audio_s, 1),
            "tool_calls": len(m.tool_calls),
            "usage": json.loads(json.dumps(m.usage.__dict__)),
            "cost_usd": round(m.usage.cost(self.backend.model) + mins * PER_MINUTE.get(self.backend.model, 0.0), 5),
            "resolver": dict(self.resolver.stats),
            "decisions": m.decisions,
            "interrupts": m.interrupts,
            "errors": m.errors[-5:],
        }
