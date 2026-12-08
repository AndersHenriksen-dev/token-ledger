"""PreToolUse hook: block shell commands that would change files in data/raw/.

Wired up in .claude/settings.json for the Bash and PowerShell tools. The `Edit(./data/raw/**)` deny rule only covers
Claude Code's own file tools, so `rm data/raw/x.csv`, `sed -i ... data/raw/x.csv` or `Set-Content` on the same file
would pass it. This hook reads the command text and denies the obvious spellings of a write, a move or a delete there.

It matches text, not behaviour, like every permission rule: a script that opens data/raw/ for writing is invisible to
it. Reading is never blocked, so `head data/raw/x.csv` and `cp data/raw/x.csv data/processed/` run as before.
"""

from __future__ import annotations

import json
import re
import sys

RAW_PATH = re.compile(r"""(?<![\w.-])(?:\./|\.\\)?data[/\\]raw(?:[/\\]|\b)""", re.IGNORECASE)

# Commands that change or remove whatever path they are given, wherever it sits in the command.
CHANGING_COMMANDS = re.compile(
    r"""(?:^|\s)(
        rm|rmdir|del|erase|rd|mv|move|ren|rename|truncate|shred|tee|touch|chmod|unlink|
        remove-item|ri|move-item|mi|rename-item|rni|set-content|sc|add-content|ac|clear-content|clc|out-file|new-item|ni|
        set-itemproperty
    )(?=\s|$)""",
    re.IGNORECASE | re.VERBOSE,
)
IN_PLACE_EDIT = re.compile(r"(?:^|\s)(?:sed|perl)\s+(?:\S+\s+)*-i", re.IGNORECASE)
GIT_DISCARD = re.compile(r"(?:^|\s)git\s+(?:checkout|restore|clean|rm|mv)\b", re.IGNORECASE)
REDIRECT_INTO_RAW = re.compile(r""">{1,2}\s*["']?(?:\./|\.\\)?data[/\\]raw""", re.IGNORECASE)
COPYING_COMMANDS = re.compile(r"(?:^|\s)(?:cp|copy|copy-item|cpi|rsync)\s", re.IGNORECASE)
SEGMENT_SEPARATORS = ("&&", "||", ";", "|", "\n")


def split_commands(line: str) -> list[str]:
    """Split a shell line into its simple commands on `;`, `|`, `&&`, `||` and newlines, outside quotes.

    A separator inside quotes is part of an argument (`sed -i 's/;/,/g' file`), so splitting on it would cut the
    command away from the file it changes.
    """
    commands: list[str] = []
    current: list[str] = []
    quote = ""
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        else:
            separator = next((sep for sep in SEGMENT_SEPARATORS if line.startswith(sep, index)), "")
            if separator:
                commands.append("".join(current))
                current = []
                index += len(separator)
                continue
        current.append(char)
        index += 1
    commands.append("".join(current))
    return commands


def last_argument(segment: str) -> str:
    """Return the last whitespace-separated word of a command, which is where cp and Copy-Item write to."""
    words = segment.split()
    return words[-1] if words else ""


def segment_writes_raw(segment: str) -> bool:
    """Say whether one simple command, with no pipes or chaining, changes something under data/raw/.

    Args:
        segment: One command from the line, already split on `;`, `|`, `&&` and `||`.

    Returns:
        True when the command names data/raw/ and is one that changes the paths it names, or copies into or
        redirects output into data/raw/.
    """
    if REDIRECT_INTO_RAW.search(segment):
        return True
    if not RAW_PATH.search(segment):
        return False
    if COPYING_COMMANDS.search(segment):
        return bool(RAW_PATH.search(last_argument(segment)))
    return bool(CHANGING_COMMANDS.search(segment) or IN_PLACE_EDIT.search(segment) or GIT_DISCARD.search(segment))


def command_writes_raw(command: str) -> bool:
    """Say whether any command in a shell line changes something under data/raw/."""
    return any(segment_writes_raw(segment.strip()) for segment in split_commands(command))


def main() -> None:
    """Read the hook payload from stdin and deny the command if it would change data/raw/."""
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        sys.exit(0)  # a malformed payload is a hook-plumbing problem, not something to block work over

    command = payload.get("tool_input", {}).get("command", "")
    if not isinstance(command, str) or not command_writes_raw(command):
        sys.exit(0)

    reason = (
        "data/raw/ is the input exactly as it arrived and is never changed (CLAUDE.md). Write derived data to "
        "data/processed/ and results to outputs/. If the raw input itself is wrong, say so and leave it to the user."
    )
    decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}
    print(json.dumps({"hookSpecificOutput": decision}))
    sys.exit(0)


if __name__ == "__main__":
    main()
