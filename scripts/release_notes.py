"""Render one dated CHANGELOG section as GitHub release notes."""

import re
import sys
from pathlib import Path

from package_release import version_from_tag


def notes_for(version: str, changelog: str) -> str:
    """Require an exact, nonempty section for the release version."""
    version_from_tag(f"v{version}")
    match = re.search(
        rf"(?m)^## {re.escape(version)}\s*\n(.*?)(?=^## |\Z)",
        changelog,
        flags=re.DOTALL | re.MULTILINE,
    )
    if match is None or not match.group(1).strip():
        raise ValueError(f"CHANGELOG.md has no notes for {version}")
    return match.group(1).strip() + "\n"


if __name__ == "__main__":
    print(notes_for(sys.argv[1], Path("CHANGELOG.md").read_text(encoding="utf-8")), end="")
