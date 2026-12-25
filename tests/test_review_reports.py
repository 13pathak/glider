"""scripts/review_reports.py against a real git repository on this disk."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts/review_reports.py"
spec = importlib.util.spec_from_file_location("review_reports", SCRIPT)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)

A, B = "20261225-100000-aaaaaa.jsonl", "20261226-100000-bbbbbb.jsonl"


def git(where, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", "-C", str(where), *who, *args], check=True, capture_output=True, text=True).stdout


def upload(src, *names):
    """As Glider does it: one commit without a parent."""
    git(src, "checkout", "-q", "--orphan", "next")
    git(src, "rm", "-rfq", "--ignore-unmatch", ".")
    (src / "reports").mkdir(exist_ok=True)
    recs = [
        {"t": 0, "type": "start", "version": "0"},
        {"t": 1, "type": "heard", "by": "pc", "text": "three", "known": True},
        {"t": 2, "type": "live_number", "by": "ear", "ok": True, "after_start_ms": 4000},
        {"t": 4, "type": "heard", "by": "pc", "text": "go back", "known": False},
        {"t": 5, "type": "wrong", "by": "pc"},
    ]
    for name in names:
        (src / "reports" / name).write_text("".join(json.dumps(r) + "\n" for r in recs))
    git(src, "add", "-A")
    git(src, "commit", "-qm", "Reports")
    git(src, "branch", "-M", "main")
    git(src, "push", "-qf", "origin", "main")


@pytest.fixture
def repos(tmp_path, monkeypatch):
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "t")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "t@example.com")
    hub, src, clone = tmp_path / "hub", tmp_path / "src", tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(hub)], check=True)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    git(src, "remote", "add", "origin", str(hub))
    (src / "README.md").write_text("x")
    git(src, "add", "-A")
    git(src, "commit", "-qm", "x")
    upload(src, A)
    subprocess.run(["git", "clone", "-q", str(hub), str(clone)], check=True)
    return hub, src, clone


def test_new_reports_are_shown_once_and_marked(repos, capsys):
    hub, src, clone = repos
    assert review.main(["show", str(clone)]) == 0
    out = capsys.readouterr().out
    assert A in out and "SLOW" in out and "RIGHT AFTER A STEP" in out and "SAID IT WAS WRONG" in out
    assert review.main(["done", str(clone), B]) == 1, "not there"
    assert review.main(["done", str(clone), A]) == 0
    capsys.readouterr()
    review.main(["show", str(clone)])
    assert capsys.readouterr().out == "nothing new\n"
    assert git(hub, "ls-tree", "--name-only", review.BRANCH) == "reviewed.json\n"
    assert git(hub, "rev-list", "--count", review.BRANCH).strip() == "1", "it does not hold on to the reports"

    upload(src, A, B)  # Glider was quicker than the mark
    review.main(["show", str(clone)])
    out = capsys.readouterr().out
    assert B in out and A not in out
    review.main(["done", str(clone), B])
    assert json.loads(git(hub, "show", f"{review.BRANCH}:reviewed.json")) == [A, B]
    upload(src, B)
    review.main(["done", str(clone), B])
    assert json.loads(git(hub, "show", f"{review.BRANCH}:reviewed.json")) == [B]


def test_an_empty_repository_has_nothing_new(tmp_path, capsys):
    hub, clone = tmp_path / "hub", tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "--bare", str(hub)], check=True)
    subprocess.run(["git", "clone", "-q", str(hub), str(clone)], check=True, capture_output=True)
    assert review.main(["show", str(clone)]) == 0
    assert capsys.readouterr().out == "nothing new\n"


def test_both_sides_agree_on_the_names():
    from glider import reports, timeline

    assert (review.BRANCH, review.FILE) == (reports.REVIEWED_BRANCH, reports.REVIEWED_FILE)
    assert review.NAME.pattern == timeline.NAME.pattern
