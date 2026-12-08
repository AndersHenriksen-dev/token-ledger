"""The settings block that turns on Claude Code's telemetry and points it at the local Collector."""

from __future__ import annotations

import json

from app.lib.shared.settings import Strict, config_for


class EnvConfig(Strict):
    """The variables to set, the extra ones for traces, and the content flags that must stay unset."""

    base: dict[str, str]
    traces: dict[str, str]
    content_flags: list[str]


CONFIG = config_for(__name__, EnvConfig)


def telemetry_env(traces: bool) -> dict[str, str]:
    """The environment variables Claude Code needs, with the traces beta only when asked for."""
    return CONFIG.base | CONFIG.traces if traces else dict(CONFIG.base)


def settings_snippet(traces: bool) -> str:
    """JSON to merge into the `env` block of `~/.claude/settings.json`, and what must stay out of it."""
    block = json.dumps({"env": telemetry_env(traces)}, indent=2)
    flags = ", ".join(CONFIG.content_flags)
    return f"{block}\n\nKeep these unset, or prompts and tool content reach the telemetry: {flags}"
