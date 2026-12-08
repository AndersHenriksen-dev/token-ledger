"""Stop hook: run the tests, and send a failing run back to the agent once before it stops.

Wired up in .claude/settings.json. A `Stop` hook that exits 1 shows its output to the human only, so the agent can
finish its turn saying the work is done while the suite is red. Exit code 2 blocks the stop and hands stderr to the
agent instead, which is what this hook does on a failing run.

It blocks at most once per stop: when Claude Code reports `stop_hook_active`, the agent is already continuing because of
this hook, and a second block could loop. On that second pass the hook lets the stop through, so a failure the agent
cannot or should not fix (a test written first, on purpose red) ends with the agent saying so rather than retrying.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

# pytest exits 5 when it collects no tests, which is the state of a fresh template, not a failure.
PASSING_EXIT_CODES = (0, 5)
TAIL_LINES = 40


def already_continuing(raw_payload: bytes) -> bool:
    """Say whether this stop comes after the hook has already blocked once.

    Args:
        raw_payload: The hook's JSON payload as read from stdin.

    Returns:
        True when the payload sets `stop_hook_active`; False for a first stop or a payload that does not parse.
    """
    try:
        payload = json.loads(raw_payload.decode("utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return False
    return bool(payload.get("stop_hook_active", False))


def tail(text: str, lines: int) -> str:
    """Keep the last lines of a test run, where pytest puts the summary of what failed."""
    return "\n".join(text.strip().splitlines()[-lines:])


def main() -> None:
    """Run the suite and block the stop once if it fails."""
    if already_continuing(sys.stdin.buffer.read()):
        sys.exit(0)

    result = subprocess.run(
        ["uv", "run", "--quiet", "pytest", "-q"],
        cwd=os.environ.get("CLAUDE_PROJECT_DIR", "."),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode in PASSING_EXIT_CODES:
        sys.exit(0)

    print(
        f"The tests fail (pytest exit code {result.returncode}). Fix them before finishing, or, if they are meant to "
        "fail for now, say which and why in your reply.\n\n" + tail(result.stdout + result.stderr, TAIL_LINES),
        file=sys.stderr,
    )
    sys.exit(2)


if __name__ == "__main__":
    main()
