"""Tests for the hook that blocks shell commands writing to data/raw/."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

HOOK_PATH = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "guard_raw_data.py"


def load_hook() -> ModuleType:
    """Import the hook from its file, since .claude/hooks/ is not a package."""
    spec = importlib.util.spec_from_file_location("guard_raw_data", HOOK_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = load_hook()


@pytest.mark.parametrize(
    "command",
    [
        "rm data/raw/orders.csv",
        "rm -rf ./data/raw/",
        "mv data/raw/a.csv data/processed/a.csv",
        "sed -i 's/;/,/g' data/raw/orders.csv",
        "echo fixed > data/raw/orders.csv",
        "python clean.py >> data/raw/log.txt",
        "cp fixed.csv data/raw/orders.csv",
        "uv run pytest && rm data/raw/x.csv",
        "cat a.csv | tee data/raw/a.csv",
        "git checkout -- data/raw/orders.csv",
        "Remove-Item data\\raw\\orders.csv",
        "Set-Content -Path .\\data\\raw\\a.csv -Value x",
        "Get-Content a.csv | Out-File data/raw/a.csv",
        "Move-Item data/raw/a.csv data/processed/",
    ],
)
def test_blocks_writes_to_raw(command: str) -> None:
    assert hook.command_writes_raw(command)


@pytest.mark.parametrize(
    "command",
    [
        "head -n 5 data/raw/orders.csv",
        "cat data/raw/orders.csv | wc -l",
        "Get-Content data\\raw\\orders.csv -TotalCount 5",
        "cp data/raw/orders.csv data/processed/orders.csv",
        "uv run python -m app.intake data/raw/orders.csv > data/processed/orders.parquet",
        "rm data/processed/orders.parquet",
        "ls data/raw",
        "rm notes/data/rawish.txt",
    ],
)
def test_lets_reads_and_other_folders_through(command: str) -> None:
    assert not hook.command_writes_raw(command)
