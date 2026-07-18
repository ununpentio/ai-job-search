"""Shared helpers for the framework-version tooling.

Used by ``check_framework_version.py`` (CI: fail on un-bumped edits) and
``check_upstream_updates.py`` (local: compare against upstream). Centralizes
the repo root, git invocation, and the tiny frontmatter/version parser both
scripts previously duplicated.

Standalone scripts import this as a sibling module (``import _framework_meta``),
which resolves because running ``python tools/<script>.py`` puts ``tools/`` on
``sys.path``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Methodology files that carry a ``framework_version`` frontmatter key.
SKILL_DIR = ".claude/skills/job-application-assistant"


def run_git(args: list[str]) -> tuple[int, str, str]:
    """Run a git command from the repo root, returning (returncode, stdout, stderr)."""
    res = subprocess.run(["git"] + args, cwd=str(ROOT), capture_output=True, text=True)
    return res.returncode, res.stdout, res.stderr


def parse_frontmatter(text: str) -> dict:
    """Parse leading ``---`` YAML-ish frontmatter into a flat string dict.

    Simple key/value parser (no nested structures): enough for the
    ``framework_version`` marker these tools care about. Returns an empty dict
    when the text has no frontmatter block.
    """
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end == -1:
        return {}
    data: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def get_framework_version(text: str) -> str | None:
    """Return the ``framework_version`` from a file's frontmatter, or None."""
    return parse_frontmatter(text).get("framework_version")
