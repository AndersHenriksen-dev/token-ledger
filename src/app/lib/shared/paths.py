"""Where the project reads its input and writes its results.

The three folders are config rather than literals spread through the code, so a project whose input
lives somewhere else changes one YAML file. Nothing here creates a folder: the code that writes
creates its own, so a run that only reads leaves nothing behind.
"""

from __future__ import annotations

from pathlib import Path

from app.lib.shared.settings import REPO_ROOT, Strict, config_for


class Paths(Strict):
    """The project's folders, each relative to the repo root."""

    raw_dir: str
    processed_dir: str
    outputs_dir: str


PATHS = config_for(__name__, Paths)


def raw_dir() -> Path:
    """The input exactly as it arrived. Never written to, which the permissions in settings.json enforce."""
    return REPO_ROOT / PATHS.raw_dir


def processed_dir() -> Path:
    """Derived data, rebuildable from the input and the code."""
    return REPO_ROOT / PATHS.processed_dir


def outputs_dir() -> Path:
    """Results meant to be read or handed over."""
    return REPO_ROOT / PATHS.outputs_dir
