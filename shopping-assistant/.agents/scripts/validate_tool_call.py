#!/usr/bin/env python3
"""PreToolUse hook script to validate and gate `run_command` executions.

Reads the Antigravity PreToolUse JSON payload from stdin and writes a JSON
decision (`allow` or `deny`) to stdout.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

# Regex patterns for destructive or high-risk shell commands.
DESTRUCTIVE_PATTERNS: list[tuple[str, str]] = [
    (
        r"\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)\b[^\n]*(?:\s+/(?:\*|\s|$)|\s+~(?:\s|$)|\s+--no-preserve-root)",
        "Recursive force deletion targeting root or home directory (`rm -rf /`)",
    ),
    (
        r"\brm\s+[^\n]*--no-preserve-root\b",
        "Deletion using `--no-preserve-root`",
    ),
    (
        r"\b(?:remove-item|ri|del|erase|rd|rmdir)\b[^\n]*(?:-recurse|-r|/s)[^\n]*(?:[a-zA-Z]:\\(?:\s|$|\*)|\\\\)",
        "Recursive deletion targeting a Windows drive root",
    ),
    (
        r"\bmkfs(?:\.[a-z0-9]+)?\b",
        "Filesystem formatting command (`mkfs`)",
    ),
    (
        r"\bdd\s+[^\n]*\bof=/dev/(?:sd|hd|nvme|vd|xvd|disk)",
        "Raw disk write via `dd`",
    ),
    (
        r":\(\)\s*\{\s*:\|:\s*&\s*\}\s*;:",
        "Shell fork bomb",
    ),
    (
        r"\b(?:curl|wget)\b[^\n]*\|\s*(?:sh|bash|zsh|pwsh|powershell)\b",
        "Piping remote script directly into a shell",
    ),
    (
        r"\bformat\s+[a-zA-Z]:",
        "Disk format command (`format <drive>:`)",
    ),
    (
        r"\b(?:iwr|irm|invoke-webrequest|invoke-restmethod)\b[^\n]*\|\s*(?:iex|invoke-expression)\b",
        "PowerShell download-and-execute pipeline (`iwr | iex`)",
    ),
    (
        r"\b(?:pwsh|powershell(?:\.exe)?)\b[^\n]*\s-(?:enc|encodedcommand)\b",
        "Encoded PowerShell command execution (`-EncodedCommand`)",
    ),
]


def extract_command(payload: dict[str, Any]) -> str:
    """Extract the command line string from a PreToolUse payload."""
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        args = tool_call.get("args")
        if isinstance(args, dict):
            for key in ("CommandLine", "commandLine", "command", "command_line", "cmd"):
                value = args.get(key)
                if isinstance(value, str):
                    return value

    # Fallback for alternative payload shapes
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        for key in ("CommandLine", "command", "cmd"):
            value = tool_input.get(key)
            if isinstance(value, str):
                return value

    return ""


def validate_command(command: str) -> tuple[bool, str]:
    """Return (is_allowed, reason) for the given command string."""
    for pattern, description in DESTRUCTIVE_PATTERNS:
        if re.search(pattern, command, flags=re.IGNORECASE):
            return False, f"Blocked destructive command: {description}."
    return True, "Command passed safety validation."


def main() -> int:
    raw = sys.stdin.read()
    if not raw.strip():
        print(
            json.dumps(
                {
                    "decision": "deny",
                    "reason": "Empty PreToolUse payload; failing closed.",
                }
            )
        )
        return 0

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(
            json.dumps(
                {
                    "decision": "deny",
                    "reason": f"Invalid PreToolUse JSON payload: {exc}",
                }
            )
        )
        return 0

    if not isinstance(payload, dict):
        print(
            json.dumps(
                {
                    "decision": "deny",
                    "reason": "PreToolUse payload must be a JSON object.",
                }
            )
        )
        return 0

    command = extract_command(payload)
    if not command.strip():
        print(
            json.dumps(
                {
                    "decision": "deny",
                    "reason": "Missing or unrecognized command in PreToolUse payload; failing closed.",
                }
            )
        )
        return 0

    allowed, reason = validate_command(command)

    if allowed:
        print(json.dumps({"decision": "allow"}))
    else:
        print(json.dumps({"decision": "deny", "reason": reason}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
