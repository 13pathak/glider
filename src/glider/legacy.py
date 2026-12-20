"""Glider was called Freefall until 21 December 2026. What a user set up
under the old name keeps working:

- Environment variables: every ``FREEFALL_<NAME>`` is also read as
  ``GLIDER_<NAME>`` when that is not set (``adopt_env``, run once when the
  package is imported, so child processes inherit both).
- Folders: ``~/.freefall`` (data: consent answers, speech models, notes,
  locks) and ``~/.config/freefall`` (config.toml) are renamed to
  ``~/.glider`` and ``~/.config/glider`` the first time they are needed, if
  the new one does not exist yet. A rename, not a copy: the speech models
  are hundreds of MB. If the rename fails (a file still open, say), the old
  folder is used as it is, so nothing is lost.

The Windows and Linux clients do the same (clients/core/src/legacy.rs).
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping
from pathlib import Path

OLD_ENV_PREFIX = "FREEFALL_"
NEW_ENV_PREFIX = "GLIDER_"


def adopt_env(environ: MutableMapping[str, str] | None = None) -> None:
    """Copy each FREEFALL_<NAME> to GLIDER_<NAME> unless that is already set."""
    env = os.environ if environ is None else environ
    for key, value in list(env.items()):
        if key.upper().startswith(OLD_ENV_PREFIX):
            env.setdefault(NEW_ENV_PREFIX + key[len(OLD_ENV_PREFIX) :], value)


def resolve(new: Path, old: Path) -> Path:
    """`new`, after moving `old` there when only `old` exists; `old` when
    that move fails and `old` is still there. The tray and its brain may both
    try at once: the one that loses finds `new` made by the other."""
    if new.exists() or not old.exists():
        return new
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        old.rename(new)
    except OSError:
        if old.exists() and not new.exists():
            return old
    return new


def data_home(home: Path | None = None) -> Path:
    """The data folder: ~/.glider (was ~/.freefall)."""
    h = Path.home() if home is None else home
    return resolve(h / ".glider", h / ".freefall")


def config_home(home: Path | None = None) -> Path:
    """The config folder: ~/.config/glider (was ~/.config/freefall)."""
    h = Path.home() if home is None else home
    return resolve(h / ".config" / "glider", h / ".config" / "freefall")
