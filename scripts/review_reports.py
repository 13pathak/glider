"""Read Glider's private reports, and mark the ones that are done with.

    python scripts/review_reports.py show ../glider-logs          what is new, one line per step
    python scripts/review_reports.py done ../glider-logs NAME...  leave these out of Glider's next upload

`../glider-logs` is a clone of the private repository that `glider reports on`
was given. Standard library and git only. How the two sides fit together is in
src/glider/reports.py.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

NAME = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}\.jsonl")
BRANCH = "claude/reviewed"  # as in src/glider/reports.py
FILE = "reviewed.json"
SLOW_MS = 3000
REACTION_S = 15.0
# Said right after a step, these often mean that the step was not the wanted one.
UNDOES = re.compile(r"\b(?:no|not that|back|undo|wrong|stop|cancel|again|other one|i said|instead)\b", re.I)


def git(repo: Path, *args: str, text: str | None = None, check: bool = True) -> str:
    # Bytes, not text=True: Windows would write "\r\n", and git takes the "\r" for a part of the file's name.
    data = None if text is None else text.encode()
    res = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, check=False)
    if check and res.returncode:
        raise SystemExit(f"error: git {args[0]} in {repo}: {res.stderr.decode(errors='replace').strip()[:300]}")
    return res.stdout.decode(errors="replace").replace("\r\n", "\n") if res.returncode == 0 else ""


def fetch(repo: Path) -> str:
    """The commit of the reports, as GitHub has it now (Glider replaces it)."""
    git(repo, "fetch", "--quiet", "--prune", "origin", "+refs/heads/*:refs/remotes/origin/*")
    head = git(repo, "ls-remote", "--symref", "origin", "HEAD")
    m = re.search(r"^ref: refs/heads/(\S+)\s+HEAD", head, re.M)
    return f"origin/{m[1]}" if m else ""


def reports(repo: Path, at: str) -> list[str]:
    paths = git(repo, "ls-tree", "--name-only", at, "reports/", check=False).splitlines() if at else []
    return sorted(p.rpartition("/")[2] for p in paths if NAME.fullmatch(p.rpartition("/")[2]))


def reviewed(repo: Path) -> set[str]:
    try:
        names = json.loads(git(repo, "show", f"origin/{BRANCH}:{FILE}", check=False) or "[]")
    except ValueError:
        return set()
    return {n for n in names if isinstance(n, str)}


def _marks(rec: dict, step: dict | None) -> list[str]:
    out = []
    if rec["type"] == "wrong":
        out.append("SAID IT WAS WRONG")
    if rec.get("ok") is False or rec.get("failed") or rec["type"] in ("error", "decision_error"):
        out.append("FAILED")
    if rec.get("repeat"):
        out.append("REPEATED")
    slow = max((rec.get(k) or 0 for k in ("ms", "after_voice_ms", "after_start_ms", "run_ms")), default=0)
    if slow > SLOW_MS and rec["type"] not in ("live_glide", "live_glided"):
        out.append("SLOW")
    if rec["type"] == "heard" and step is not None:
        if rec["t"] - step["t"] < REACTION_S and UNDOES.search(rec.get("text", "")):
            out.append("RIGHT AFTER A STEP")
    return out


def digest(text: str) -> list[str]:
    """One line per record, with a mark on what deserves a look."""
    out, step, last = [], None, None
    for line in text.splitlines():
        rec = json.loads(line)
        marks = _marks(rec, step)
        if rec["type"] == "heard":
            if last and last["text"].casefold() == rec["text"].casefold() and rec["by"] == last["by"]:
                marks.append("SAID AGAIN")
            last = rec
        elif rec["type"] not in ("start", "end", "live_state", "timing", "live_unused"):
            step = rec
        rest = " ".join(
            f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in rec.items() if k not in ("t", "type", "clocks")
        )
        out.append(f"{rec['t']:9.1f}  {rec['type']:<12} {rest}" + (f"   <-- {', '.join(marks)}" if marks else ""))
    return out


def show(repo: Path) -> int:
    at = fetch(repo)
    done = reviewed(repo)
    new = [n for n in reports(repo, at) if n not in done]
    if not new:
        print("nothing new")
        return 0
    for name in new:
        print(f"== {name}")
        print("\n".join(digest(git(repo, "show", f"{at}:reports/{name}"))))
    print(f"\n{len(new)} new report(s)")
    return 0


def mark(repo: Path, names: list[str]) -> int:
    at = fetch(repo)
    there = reports(repo, at)
    if unknown := [n for n in names if n not in there]:
        print(f"error: not in the repository: {', '.join(unknown)}", file=sys.stderr)
        return 1
    # Names that are gone from the repository need no mark any more.
    keep = sorted((reviewed(repo) | set(names)) & set(there))
    blob = git(repo, "hash-object", "-w", "--stdin", text=json.dumps(keep, indent=1) + "\n").strip()
    tree = git(repo, "mktree", text=f"100644 blob {blob}\t{FILE}\n").strip()
    # On this branch's own history, never on the reports: those must stay deletable.
    before = git(repo, "rev-parse", "--verify", "--quiet", f"origin/{BRANCH}", check=False).strip()
    commit = git(repo, "commit-tree", tree, *(["-p", before] if before else []), "-m", "Reviewed").strip()
    git(repo, "push", "--quiet", "origin", f"{commit}:refs/heads/{BRANCH}")
    print(f"{len(names)} report(s) marked as reviewed")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show").add_argument("repo", type=Path)
    d = sub.add_parser("done")
    d.add_argument("repo", type=Path)
    d.add_argument("names", nargs="+")
    args = p.parse_args(argv)
    return show(args.repo) if args.cmd == "show" else mark(args.repo, args.names)


if __name__ == "__main__":
    sys.exit(main())
