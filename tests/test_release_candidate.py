"""Check automatic stable-release candidate selection."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from release_candidate import select_beta_tag


class ReleaseCandidateTests(unittest.TestCase):
    def test_selects_latest_published_beta_for_final_pr_head(self):
        head = "a" * 40
        prefix = "v2026.12.27-beta.pr12.gaaaaaaaaaaaa.r"
        releases = [
            {"tag_name": prefix + "10", "prerelease": True, "draft": False},
            {"tag_name": prefix + "11", "prerelease": True, "draft": True},
            {"tag_name": prefix + "12", "prerelease": False, "draft": False},
            {"tag_name": "v2026.12.27-beta.pr12.gbbbbbbbbbbbb.r99", "prerelease": True, "draft": False},
            {"tag_name": "v2026.12.27-beta.pr13.gaaaaaaaaaaaa.r99", "prerelease": True, "draft": False},
            {"tag_name": prefix + "9", "prerelease": True, "draft": False},
        ]
        self.assertEqual(select_beta_tag(releases, "2026.12.27", 12, head), prefix + "10")

    def test_rejects_missing_published_beta_and_invalid_identity(self):
        with self.assertRaisesRegex(ValueError, "No published beta"):
            select_beta_tag([], "2026.12.27", 12, "a" * 40)
        with self.assertRaisesRegex(ValueError, "Invalid merged PR"):
            select_beta_tag([], "2026.12.27", 12, "not-a-sha")
        with self.assertRaisesRegex(ValueError, "format"):
            select_beta_tag([], "not-a-version", 12, "a" * 40)
