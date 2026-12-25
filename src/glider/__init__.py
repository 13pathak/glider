"""Glider: open-source, model-agnostic voice-and-screen computer-use agent for macOS and Windows."""

__version__ = "0.5.0"

from .legacy import adopt_env as _adopt_env

# Variables set under the old name (FREEFALL_*) keep working: see legacy.py.
_adopt_env()
