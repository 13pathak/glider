"""Sending the private report. GitHub is a few dicts behind httpx.MockTransport."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from glider import cli, reports
from glider.clock import SessionClock
from glider.config import Config
from glider.reports import REVIEWED_BRANCH, ReportError, Reports
from glider.server.session import Session

REPO = "you/glider-logs"
TOKEN = "github_pat_example_0123456789"


class FakeHub:
    """One repository: `files` on its default branch, `reviewed` on the other."""

    def __init__(self, private=True, files=None, name=REPO):
        self.private, self.files, self.name = private, files, name  # files None: no commit yet
        self.reviewed: list[str] | None = None
        self.commits: list[dict] = []
        self.blobs: dict[str, str] = {}
        self.calls: list[str] = []
        self.fail: dict[str, int] = {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.github.com" and req.headers["authorization"] == f"Bearer {TOKEN}"
        path = req.url.path.removeprefix(f"/repos/{REPO}")
        self.calls.append(f"{req.method} {path}")
        body = json.loads(req.content) if req.content else {}
        for part, status in self.fail.items():
            if part in self.calls[-1]:
                return httpx.Response(status, json={"message": f"no {TOKEN}"})
        if path == "":
            kind = "private" if self.private else "public"
            return httpx.Response(
                200,
                json={"full_name": self.name, "private": self.private, "visibility": kind, "default_branch": "main"},
            )
        if req.method == "GET" and path == "/git/trees/main":
            if self.files is None:
                return httpx.Response(409, json={"message": "Git Repository is empty."})
            tree = [{"path": p, "type": "blob", "sha": self.blob(t)} for p, t in self.files.items()]
            if any(p.startswith("reports/") for p in self.files):
                tree.append({"path": "reports", "type": "tree", "sha": "t"})
            return httpx.Response(200, json={"tree": tree, "truncated": False})
        if req.method == "GET" and path == "/contents/reviewed.json":
            assert req.url.params["ref"] == REVIEWED_BRANCH
            return httpx.Response(404) if self.reviewed is None else httpx.Response(200, json=self.reviewed)
        if self.files is None and path.startswith("/git/"):
            return httpx.Response(409, json={"message": "Git Repository is empty."})
        if req.method == "PUT" and path == "/contents/README.md":
            self.files = {"README.md": ""}
            return httpx.Response(201, json={})
        if path == "/git/trees":
            assert "base_tree" not in body
            self.tree = {i["path"]: i["content"] if "content" in i else self.blobs[i["sha"]] for i in body["tree"]}
            return httpx.Response(201, json={"sha": "tree1"})
        if path == "/git/commits":
            self.commits.append(body)
            return httpx.Response(201, json={"sha": "commit1"})
        if req.method == "PATCH" and path == "/git/refs/heads/main":
            assert body == {"sha": "commit1", "force": True}
            self.files = dict(self.tree)
            return httpx.Response(200, json={})
        raise AssertionError(self.calls[-1])

    def blob(self, text: str) -> str:
        sha = f"b{abs(hash(text))}"
        self.blobs[sha] = text
        return sha

    @property
    def wrote(self) -> bool:
        return any(not c.startswith("GET") for c in self.calls)

    def names(self) -> set[str]:
        return {p.removeprefix("reports/") for p in self.files or {} if p.startswith("reports/")}


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv(reports.TOKEN_ENV, TOKEN)
    monkeypatch.setattr(reports._credentials, "available", lambda: False)


def made(tmp_path, hub, on=True) -> Reports:
    r = Reports(tmp_path, httpx.MockTransport(hub))
    if on:
        r.turn_on(REPO, TOKEN)
        hub.calls.clear()
    return r


def part(r: Reports, said="sure grid"):
    line = r.open(SessionClock(), "s_1")
    line.heard(said, "pc")
    line.close()
    return r.waiting()[-1].name


def test_the_first_upload_goes_into_an_empty_repository(tmp_path):
    hub = FakeHub()
    r = made(tmp_path, hub)
    name = part(r)
    assert r.send() == 1
    assert hub.names() == {name} and "sure grid" in hub.files[f"reports/{name}"]
    assert "glider reports off" in hub.files["README.md"]
    assert r.waiting() == [], "sent: no copy stays here"
    hub.calls.clear()
    assert r.send() is None and hub.calls == []


def test_an_upload_has_no_history_and_leaves_out_what_was_reviewed(tmp_path):
    hub = FakeHub()
    r = made(tmp_path, hub)
    first = part(r)
    r.send()
    second = part(r, "foster")
    r.send()
    assert hub.names() == {first, second}, "not reviewed yet"
    hub.reviewed = [first, "../README.md", 7]
    third = part(r)
    r.send()
    assert hub.names() == {second, third}
    assert "foster" in hub.files[f"reports/{second}"]
    assert all(c["parents"] == [] for c in hub.commits)


@pytest.mark.parametrize("change", [{"private": False}, {"name": "you/other"}])
def test_nothing_is_sent_to_a_repository_that_is_not_private(tmp_path, change):
    hub = FakeHub()
    r = made(tmp_path, hub)
    part(r)
    vars(hub).update(change)
    with pytest.raises(ReportError):
        r.send()
    assert not hub.wrote and len(r.waiting()) == 1
    with pytest.raises(ReportError):
        Reports(tmp_path / "new", httpx.MockTransport(hub)).turn_on(REPO, TOKEN)
    assert not (tmp_path / "new").exists()


def test_a_repository_with_other_work_in_it_is_refused(tmp_path):
    hub = FakeHub(files={"README.md": "x", "src/app.py": "work"})
    with pytest.raises(ReportError, match="holds other files"):
        made(tmp_path, hub)
    hub = FakeHub()
    r = made(tmp_path, hub)
    part(r)
    hub.files = {"src/app.py": "work"}
    with pytest.raises(ReportError, match="holds other files"):
        r.send()
    assert not hub.wrote and hub.files == {"src/app.py": "work"}


@pytest.mark.parametrize(
    "name", ["13pathak/glider", "13pathak/Glider", "glider-logs", "a/b/c", "https://example.com/a"]
)
def test_names_that_cannot_be_right(tmp_path, name):
    with pytest.raises(ReportError):
        Reports(tmp_path, httpx.MockTransport(FakeHub())).turn_on(name, TOKEN)


def test_a_failure_is_kept_for_status_without_the_token(tmp_path):
    hub = FakeHub()
    r = made(tmp_path, hub)
    part(r)
    for status, words in ((401, "expired"), (403, "Contents"), (404, "not found"), (500, "500")):
        hub.fail = {"POST /git/trees": status}
        r.send_quietly()
        last = r.settings()["last"]
        assert last["ok"] is False and words in last["note"] and TOKEN not in json.dumps(r.settings())
        assert len(r.waiting()) == 1, "tried again next time"
    hub.fail = {}
    r.send_quietly()
    assert r.settings()["last"]["ok"] is True and r.waiting() == []


def test_off_is_the_default_and_keeps_nothing(tmp_path):
    r = Reports(tmp_path)
    assert r.repo is None and r.open(SessionClock(), "s_1") is None
    s = Session(Config(data_dir=str(tmp_path)))
    assert s.timeline is None and s.telemetry is None
    assert list(tmp_path.iterdir()) == []


def test_turning_it_off_deletes_what_was_waiting(tmp_path):
    hub = FakeHub()
    r = made(tmp_path, hub)
    part(r)
    r.open(SessionClock(), "s_2").heard("click", "pc")
    r.turn_off()
    assert r.repo is None and list((tmp_path / "reports").iterdir()) == []
    assert r.send() is None and not hub.calls


def test_a_brain_sends_what_was_left_and_again_when_live_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "FIRST_S", 0.01)
    monkeypatch.setattr(reports, "SETTLE_S", 0)
    monkeypatch.setattr(reports, "CHECK_S", 0.01)
    hub = FakeHub()
    r = made(tmp_path, hub)
    first = part(r)

    async def until(true):
        async with asyncio.timeout(5):
            while not true():
                await asyncio.sleep(0.01)

    async def run():
        cfg = Config(data_dir=str(tmp_path))
        cfg.reports = r
        s = Session(cfg)
        job = asyncio.create_task(r.run())
        await until(lambda: hub.names() == {first} and not r.waiting())
        s.telemetry.event("live_number", kind="pick", ok=False, fail="moved", title="Pay Ann")
        await s.emit("error", code="audio", message="Ann")
        await s.emit("live.state", on=False, provider="fake")
        await until(lambda: len(hub.names()) == 2 and not r.waiting())
        sent = "".join(hub.files.values())
        assert '"fail": "moved"' in sent and '"code": "audio"' in sent and "Ann" not in sent
        s.timeline.heard("click", "pc")
        made(tmp_path, hub, on=False).turn_off()  # by the command, in another process
        async with asyncio.timeout(5):
            await job
        assert s.timeline.closed and list((tmp_path / "reports").iterdir()) == []

    asyncio.run(run())


def test_the_command(tmp_path, monkeypatch, capsys):
    hub = FakeHub()
    monkeypatch.setenv("GLIDER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: Config(data_dir=str(tmp_path)))
    real = Reports.__init__
    monkeypatch.setattr(Reports, "__init__", lambda self, d, transport=None: real(self, d, httpx.MockTransport(hub)))

    def run(*words):
        code = cli.main(["reports", *words])
        out = capsys.readouterr()
        assert TOKEN not in out.out + out.err
        return code, out.out + out.err

    assert run() == (0, "Reports are off: nothing is kept or sent.\n")
    hub.private = False
    code, said = run("on", REPO)
    assert code == 1 and "not private" in said
    hub.private = True
    assert run("on", REPO)[0] == 0
    part(Reports(tmp_path))
    assert "sure grid" in run("show")[1]
    assert "Waiting: 1" in run("status")[1]
    assert "Sent 1" in run("send")[1]
    assert run("off")[0] == 0 and "off" in run("status")[1]


@pytest.mark.skipif(not hasattr(__import__("ctypes"), "WinDLL"), reason="Windows Credential Manager")
def test_the_token_is_kept_by_windows(monkeypatch):
    import os

    from glider import _credentials

    monkeypatch.undo()
    target = f"Glider/test-{os.getpid()}"
    assert _credentials.read(target) is None
    _credentials.write(target, "example-one")
    _credentials.write(target, "example-two")
    try:
        assert _credentials.read(target) == "example-two"
    finally:
        _credentials.delete(target)
    assert _credentials.read(target) is None
    _credentials.delete(target)
