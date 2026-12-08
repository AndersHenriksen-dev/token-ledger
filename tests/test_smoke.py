"""Smoke test: the package imports and the toolchain runs, so CI is green from the first commit."""

from __future__ import annotations

import app


def test_package_imports() -> None:
    assert app.__doc__ is not None
