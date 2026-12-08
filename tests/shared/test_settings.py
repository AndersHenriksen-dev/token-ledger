"""Tests for reading config files: the path mirror, and what happens to a bad file."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.lib.shared.settings import CONFIG_DIR, Strict, config_path, read_config


class Shape(Strict):
    count: int
    label: str


class TestConfigPath:
    def test_mirrors_the_module_path(self) -> None:
        assert config_path("app.lib.shared.paths") == CONFIG_DIR / "shared" / "paths.yaml"

    def test_handles_a_deeper_area(self) -> None:
        assert config_path("app.lib.intake.dates") == CONFIG_DIR / "intake" / "dates.yaml"


class TestReadConfig:
    def write(self, directory: Path, contents: object) -> Path:
        path = directory / "shape.yaml"
        path.write_text(yaml.safe_dump(contents), encoding="utf-8")
        return path

    def test_reads_a_file_into_a_typed_object(self, tmp_path: Path) -> None:
        path = self.write(tmp_path, {"count": 3, "label": "rows"})
        assert read_config(path, Shape) == Shape(count=3, label="rows")

    def test_rejects_an_unknown_key(self, tmp_path: Path) -> None:
        path = self.write(tmp_path, {"count": 3, "label": "rows", "typo": 1})
        with pytest.raises(ValidationError):
            read_config(path, Shape)

    def test_rejects_a_wrong_type(self, tmp_path: Path) -> None:
        path = self.write(tmp_path, {"count": "three", "label": "rows"})
        with pytest.raises(ValidationError):
            read_config(path, Shape)

    def test_rejects_a_missing_key(self, tmp_path: Path) -> None:
        path = self.write(tmp_path, {"count": 3})
        with pytest.raises(ValidationError):
            read_config(path, Shape)
