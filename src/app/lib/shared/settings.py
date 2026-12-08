"""Reading config files, so no module carries its own tunables as literals.

Each config file belongs to one Python file and mirrors its path: `lib/shared/paths.py` reads
`config/shared/paths.yaml`. Pydantic checks every file as it is read, so a typo in a key fails when
the module loads rather than halfway through a run.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, TypeAdapter

REPO_ROOT = Path(__file__).resolve().parents[4]
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
_LIB_PREFIX = "app.lib."


class Strict(BaseModel):
    """A model that refuses unknown fields, so a misspelled key fails instead of being ignored."""

    model_config = ConfigDict(extra="forbid")


def config_path(module: str) -> Path:
    """Where a module's config file is: `app.lib.shared.paths` reads `config/shared/paths.yaml`."""
    return CONFIG_DIR.joinpath(*module.removeprefix(_LIB_PREFIX).split(".")).with_suffix(".yaml")


def read_config[T](path: Path, shape: type[T]) -> T:
    """Read one YAML file and check it against a shape, so the rest of the code works with typed objects."""
    with path.open(encoding="utf-8") as file:
        return TypeAdapter(shape).validate_python(yaml.safe_load(file))


def config_for[T](module: str, shape: type[T]) -> T:
    """Read a module's own config file. Pass `__name__`, which keeps the two paths matched."""
    return read_config(config_path(module), shape)
