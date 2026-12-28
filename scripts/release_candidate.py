"""Find the published beta for the final head of a merged release PR."""

import json
import re
import sys

from package_release import version_from_tag


def select_beta_tag(releases: list[dict], version: str, pr_number: int, head_sha: str) -> str:
    """Choose the newest published prerelease for this exact version and PR head."""
    version_from_tag(f"v{version}")
    if pr_number < 1 or not re.fullmatch(r"[0-9a-f]{40}", head_sha):
        raise ValueError("Invalid merged PR number or head SHA")
    pattern = re.compile(
        rf"v{re.escape(version)}-beta\.pr{pr_number}\.g{head_sha[:12]}\.r([1-9][0-9]*)"
    )
    candidates = []
    for release in releases:
        if release.get("prerelease") is not True or release.get("draft") is not False:
            continue
        tag = release.get("tag_name", "")
        match = pattern.fullmatch(tag)
        if match:
            candidates.append((int(match.group(1)), tag))
    if not candidates:
        raise ValueError("No published beta matches the merged PR's final head and version")
    return max(candidates)[1]


if __name__ == "__main__":
    print(select_beta_tag(json.load(sys.stdin), sys.argv[1], int(sys.argv[2]), sys.argv[3]))
