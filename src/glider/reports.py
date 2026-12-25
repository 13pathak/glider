"""Private reports: the user's own Glider sends its timeline (timeline.py) to a
private GitHub repository of theirs, where they, or an assistant they run,
read what went wrong. Off for everyone until `glider reports on <owner/repo>`.

What this module promises:

- Nothing is written or sent while it is off.
- Before every upload GitHub is asked whether the repository is private. If it
  is not, or the answer is not clear, nothing is sent.
- A repository that holds anything but reports is refused: an upload replaces
  the branch, history included, and must never cost somebody their work.
- The branch always has one commit, with only the reports nobody has reviewed.
  A reader lists what it is done with in `reviewed.json` on `claude/reviewed`;
  those go at the next upload. (GitHub can keep unreachable commits for a while.)
- The token is read from Windows Credential Manager, or from
  GLIDER_REPORTS_TOKEN, and is never written to a file, a log or an error.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

import httpx

from . import _credentials
from .clock import SessionClock
from .redact import error_text
from .timeline import NAME, Timeline, folder, seal_left

SETTINGS = "reports.json"
TOKEN_ENV = "GLIDER_REPORTS_TOKEN"
TARGET = "Glider/GITHUB_REPORTS_TOKEN"
API = "https://api.github.com"
REVIEWED_BRANCH = "claude/reviewed"
REVIEWED_FILE = "reviewed.json"
REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")
PUBLIC_REPO = "13pathak/glider"

CHECK_S = 10.0  # how soon a running brain sees that they were turned off
FIRST_S = 20.0  # after the brain starts: what the last run left behind
EVERY_S = 30 * 60.0
SETTLE_S = 3.0  # after Live ends, for its last events
MAX_FILES = 300  # in the repository; the oldest go first
MAX_BYTES = 3_000_000  # one upload

README = """# Glider reports

Private. Glider on your PC writes here what it heard, which kind of step it took, whether that worked and how long
it took. Keys, typed text, window titles and what was on the screen are left out.

Each upload replaces this branch and its history, so do not keep anything else here. Reports listed in
`reviewed.json` on the branch `claude/reviewed` are left out of the next upload.

To stop: run `glider reports off` on the PC, then delete this repository.
"""


class ReportError(Exception):
    """Why nothing was sent, in words for the user. Never holds the token."""


class GitHub:
    """The few calls an upload needs, for one repository."""

    def __init__(self, repo: str, token: str, transport: httpx.BaseTransport | None = None):
        self.repo = repo
        self.url = f"{API}/repos/{repo}"
        self.http = httpx.Client(
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "Glider-reports",
            },
            timeout=30.0,
            follow_redirects=False,  # a renamed repository is another one until the user says so
            transport=transport,
        )

    def __enter__(self) -> GitHub:
        return self

    def __exit__(self, *_: object) -> None:
        self.http.close()

    def _call(self, method: str, path: str, *, ok: tuple[int, ...] = (200, 201), **kw) -> httpx.Response:
        try:
            r = self.http.request(method, self.url + path, **kw)
        except httpx.HTTPError as exc:
            raise ReportError(f"GitHub could not be reached ({type(exc).__name__}).") from None
        if r.status_code in ok:
            return r
        if r.status_code == 401:
            raise ReportError("GitHub did not accept the token. It may have expired: run `glider reports on` again.")
        if r.status_code in (301, 302, 307, 404):
            raise ReportError(f"{self.repo} was not found. Check its name, and that the token covers it.")
        if r.status_code == 403:
            raise ReportError(f"GitHub refused. The token needs Contents: Read and write on {self.repo}.")
        raise ReportError(f"GitHub answered {r.status_code}.")

    def private(self) -> str:
        """The default branch, once GitHub has said the repository is private."""
        r = self._call("GET", "").json()
        if str(r.get("full_name", "")).casefold() != self.repo.casefold():
            raise ReportError(f"GitHub answered for another repository than {self.repo}.")
        if r.get("private") is not True or r.get("visibility", "private") != "private":
            raise ReportError(f"{self.repo} is not private, so nothing was sent.")
        return r.get("default_branch") or "main"

    def reports(self, branch: str) -> dict[str, str] | None:
        """name -> blob of the reports in the repository; None when it is empty."""
        r = self._call("GET", f"/git/trees/{branch}", params={"recursive": "1"}, ok=(200, 404, 409))
        if r.status_code != 200:
            return None
        tree = r.json()
        out = {}
        for item in tree.get("tree", []):
            where, _, name = item["path"].partition("/")
            if item["type"] == "blob" and where == "reports" and NAME.fullmatch(name):
                out[name] = item["sha"]
            elif item["path"] not in ("reports", "README.md"):
                raise ReportError(
                    f"{self.repo} holds other files ({item['path'][:60]}). Reports replace everything in their "
                    "repository, so they need an empty one."
                )
        if tree.get("truncated"):
            raise ReportError(f"{self.repo} is too large to be a reports repository.")
        return out

    def reviewed(self) -> set[str]:
        r = self._call(
            "GET",
            f"/contents/{REVIEWED_FILE}",
            params={"ref": REVIEWED_BRANCH},
            headers={"Accept": "application/vnd.github.raw+json"},
            ok=(200, 404),
        )
        if r.status_code != 200:
            return set()
        try:
            names = r.json()
        except ValueError:
            return set()
        return {n for n in names if isinstance(n, str) and NAME.fullmatch(n)} if isinstance(names, list) else set()

    def replace(self, branch: str, kept: dict[str, str], new: dict[str, str], empty: bool) -> None:
        """Make the branch one commit without a parent: `kept` as it is, and `new`."""
        if empty:  # the git calls below refuse a repository without a commit
            body = {"message": "Reports", "content": ""}
            self._call("PUT", "/contents/README.md", json=body)
        file = {"mode": "100644", "type": "blob"}
        tree = [{"path": "README.md", **file, "content": README}]
        tree += [{"path": f"reports/{name}", **file, "sha": sha} for name, sha in kept.items() if name not in new]
        tree += [{"path": f"reports/{name}", **file, "content": text} for name, text in new.items()]
        sha = self._call("POST", "/git/trees", json={"tree": tree}).json()["sha"]
        commit = {"message": "Reports", "tree": sha, "parents": []}
        sha = self._call("POST", "/git/commits", json=commit).json()["sha"]
        self._call("PATCH", f"/git/refs/heads/{branch}", json={"sha": sha, "force": True})


def token() -> str | None:
    if value := os.environ.get(TOKEN_ENV, "").strip():
        return value
    if not _credentials.available():
        return None
    with suppress(OSError):
        return _credentials.read(TARGET)
    return None


class Reports:
    """The setting, the parts on this computer and their upload."""

    def __init__(self, data_dir: str | Path, transport: httpx.BaseTransport | None = None):
        self.path = Path(data_dir).expanduser() / SETTINGS
        self.where = folder(data_dir)
        self.transport = transport
        self.live: list[Timeline] = []
        self._wake: asyncio.Event | None = None

    # ------------------------------------------------------------- the setting
    def settings(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, **fields: object) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({**self.settings(), **fields}, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    @property
    def repo(self) -> str | None:
        """Where reports go; None while they are off."""
        s = self.settings()
        repo = s.get("repo")
        return repo if s.get("on") is True and isinstance(repo, str) and REPO.fullmatch(repo) else None

    def turn_on(self, repo: str, secret: str) -> None:
        """Checked with GitHub first; nothing is kept when that fails."""
        repo = repo.strip().removeprefix("https://github.com/").removesuffix("/").removesuffix(".git")
        if not REPO.fullmatch(repo):
            raise ReportError("Name the repository as owner/name, such as you/glider-logs.")
        if repo.casefold() == PUBLIC_REPO:
            raise ReportError("That is Glider's own public repository. Reports need a private one of yours.")
        with GitHub(repo, secret, self.transport) as hub:
            hub.reports(hub.private())
        if _credentials.available():
            _credentials.write(TARGET, secret)
        self._save(on=True, repo=repo, last=None)

    def turn_off(self) -> int:
        """Forgets the token and what was not sent yet; how many files that was."""
        self._save(on=False, last=None)
        if _credentials.available():
            _credentials.delete(TARGET)
        return self.clear()

    def clear(self) -> int:
        """Delete every part here. Windows keeps the one a running Glider has
        open: that brain drops it itself (`run`), or the next one clears it."""
        for line in self.live:
            line.drop()
        self.live = []
        gone = 0
        for p in self.where.glob("*"):
            if p.suffix in (".jsonl", ".raw", ".sealing"):
                with suppress(OSError):
                    p.unlink()
                    gone += 1
        return gone

    def waiting(self) -> list[Path]:
        return sorted(p for p in self.where.glob("*.jsonl") if NAME.fullmatch(p.name))

    # -------------------------------------------------------------- in a brain
    def open(self, clock: SessionClock, session_id: str) -> Timeline | None:
        if self.repo is None:
            return None
        line = Timeline(self.where, clock, session_id, sys.platform)
        self.live.append(line)
        return line

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    def seal(self) -> None:
        self.live = [line for line in self.live if not line.closed]
        for line in self.live:
            line.rotate()
        seal_left(self.where)

    async def run(self) -> None:
        """While the brain runs: send now and then, and when Live ends."""
        self._wake = asyncio.Event()
        due = time.monotonic() + FIRST_S
        while self.repo is not None:
            with suppress(TimeoutError):
                async with asyncio.timeout(max(0.0, min(CHECK_S, due - time.monotonic()))):
                    await self._wake.wait()
                await asyncio.sleep(SETTLE_S)
                due = time.monotonic()
            if time.monotonic() < due or self.repo is None:
                continue
            self._wake.clear()
            due = time.monotonic() + EVERY_S
            with suppress(OSError):
                self.seal()
            await asyncio.to_thread(self.send_quietly)
        self.clear()  # turned off while the brain runs: nothing more is kept until its next start

    # ------------------------------------------------------------- the upload
    def send_quietly(self) -> None:
        """For the brain: a failure is kept for `glider reports status`."""
        try:
            sent = self.send()
        except ReportError as exc:
            note, ok = str(exc), False
        except Exception as exc:
            note, ok = error_text(exc), False
        else:
            if sent is None:
                return
            note, ok = f"{sent} new", True
        with suppress(OSError):
            self._save(last={"at": datetime.now(UTC).isoformat(timespec="seconds"), "ok": ok, "note": note})

    def send(self) -> int | None:
        """Upload what is sealed. None: nothing was waiting."""
        repo, files = self.repo, self.waiting()
        if repo is None or not files:
            return None
        secret = token()
        if not secret:
            raise ReportError("There is no token on this computer. Run `glider reports on` again.")
        new: dict[str, str] = {}
        size = 0
        for path in files:
            text = path.read_text(encoding="utf-8")
            size += len(text)
            if new and size > MAX_BYTES:
                break  # the rest goes with the next one
            new[path.name] = text
        with GitHub(repo, secret, self.transport) as hub:
            branch = hub.private()
            there = hub.reports(branch)
            done = hub.reviewed() if there else set()
            kept = {n: sha for n, sha in (there or {}).items() if n not in done}
            for name in sorted({*kept, *new})[:-MAX_FILES]:
                kept.pop(name, None)
                new.pop(name, None)
            hub.replace(branch, kept, new, empty=there is None)
        for path in files:
            if path.name in new:
                path.unlink(missing_ok=True)
        return len(new)
