"""Tests for the Stop hook that sends a failing test run back to the agent once."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

HOOK_PATH = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "run_tests_before_stop.py"


def load_hook() -> ModuleType:
    """Import the hook from its file, since .claude/hooks/ is not a package."""
    spec = importlib.util.spec_from_file_location("run_tests_before_stop", HOOK_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = load_hook()


def test_first_stop_is_not_continuing() -> None:
    assert not hook.already_continuing(b'{"stop_hook_active": false}')


def test_second_stop_is_continuing() -> None:
    assert hook.already_continuing(b'{"stop_hook_active": true}')


def test_bom_from_powershell_is_accepted() -> None:
    assert hook.already_continuing('{"stop_hook_active": true}'.encode("utf-8-sig"))


def test_unreadable_payload_counts_as_first_stop() -> None:
    assert not hook.already_continuing(b"not json")


def test_tail_keeps_the_summary_lines() -> None:
    assert hook.tail("a\nb\nc\nd\n", 2) == "c\nd"
