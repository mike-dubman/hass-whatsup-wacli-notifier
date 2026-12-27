"""Exercise beta validation, promotion checks and release-note extraction."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from release_checks import BINARY_NAME, COMPONENT, HACS_ZIP_NAME, ZIP_NAME, check_beta, check_promotion, release_files
from release_notes import notes_for

VERSION = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))["version"]


class PipelineTests(unittest.TestCase):
    def test_source_manifest_has_release_notes(self):
        manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(notes_for(manifest["version"], changelog).startswith("- "))

    def make_beta(self, directory: Path, tag: str) -> None:
        binary = b"sample static binary"
        (directory / BINARY_NAME).write_bytes(binary)
        (directory / "LICENSE.wacli").write_text("sample license", encoding="utf-8")
        metadata = {
            "version": VERSION,
            "url": f"https://github.com/example/project/releases/download/{tag}/{BINARY_NAME}",
            "sha256": hashlib.sha256(binary).hexdigest(),
        }
        with zipfile.ZipFile(directory / ZIP_NAME, "w") as archive:
            for path in COMPONENT.rglob("*"):
                if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                    continue
                content = json.dumps(metadata).encode() if path.name == "binary.json" else path.read_bytes()
                archive.writestr(str(path), content)
            archive.writestr(str(COMPONENT / "LICENSE"), (ROOT / "LICENSE").read_bytes())
        with zipfile.ZipFile(directory / ZIP_NAME) as manual, zipfile.ZipFile(directory / HACS_ZIP_NAME, "w") as hacs:
            prefix = f"{COMPONENT}/"
            for name in manual.namelist():
                hacs.writestr(name.removeprefix(prefix), manual.read(name))

    def test_beta_and_promotion_match_source(self):
        tag = f"v{VERSION}-beta.pr12.gaaaaaaaaaaaa.r345"
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"GITHUB_REPOSITORY": "example/project"}
        ):
            directory = Path(temp)
            self.make_beta(directory, tag)
            candidate = {
                "pr": 12, "run_id": 345, "sha": "a" * 40,
                "head_repository": "example/fork", "head_ref": "feature",
                "version": VERSION,
            }
            event = {"workflow_run": {
                "event": "pull_request", "conclusion": "success", "id": 345,
                "head_branch": "feature", "head_repository": {"full_name": "example/fork"},
                "pull_requests": [],
            }}
            pr = {
                "number": 12, "state": "open", "base": {"ref": "main"},
                "head": {"sha": "a" * 40, "ref": "feature", "repo": {"full_name": "example/fork"}},
            }
            paths = [directory / name for name in ("candidate.json", "event.json", "pr.json")]
            for path, body in zip(paths, (candidate, event, pr), strict=True):
                path.write_text(json.dumps(body), encoding="utf-8")
            self.assertEqual(check_beta(*paths, directory)["tag"], tag)
            self.assertEqual(check_promotion(directory, tag), VERSION)
            pr["head"]["sha"] = "b" * 40
            paths[2].write_text(json.dumps(pr), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "current open PR head"):
                check_beta(*paths, directory)
            candidate["sha"] = "b" * 40
            paths[0].write_text(json.dumps(candidate), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Release metadata does not match"):
                check_beta(*paths, directory)

    def test_release_notes_require_dated_section(self):
        changelog = "# Changelog\n\n## 2026.12.24\n\n- First release.\n\n## 2026.12.25\n\n- Next.\n"
        self.assertEqual(notes_for("2026.12.24", changelog), "- First release.\n")
        with self.assertRaisesRegex(ValueError, "no notes"):
            notes_for("2026.12.26", changelog)

    def test_beta_rejects_archive_path_traversal(self):
        tag = f"v{VERSION}-pr12-345"
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.make_beta(directory, tag)
            with zipfile.ZipFile(directory / ZIP_NAME, "a") as archive:
                archive.writestr("custom_components/wacli_notify/../escape", b"unsafe")
            with self.assertRaisesRegex(ValueError, "Unexpected release ZIP path"):
                release_files(directory, tag, "example/project", compare_source=False)

    def test_beta_rejects_mismatched_hacs_zip(self):
        tag = f"v{VERSION}-pr12-345"
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.make_beta(directory, tag)
            with zipfile.ZipFile(directory / HACS_ZIP_NAME, "a") as archive:
                archive.writestr("extra.py", b"unreviewed")
            with self.assertRaisesRegex(ValueError, "HACS ZIP file list differs"):
                release_files(directory, tag, "example/project", compare_source=False)

    def test_trusted_publisher_checks_optional_arm64_artifact(self):
        tag = f"v{VERSION}-pr12-345"
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.make_beta(directory, tag)
            arm_binary = b"sample arm64 binary"
            (directory / "wacli-linux-arm64").write_bytes(arm_binary)
            metadata = {
                "version": VERSION,
                "url": f"https://github.com/example/project/releases/download/{tag}/wacli-linux-arm64",
                "sha256": hashlib.sha256(arm_binary).hexdigest(),
            }
            with zipfile.ZipFile(directory / ZIP_NAME, "a") as archive:
                archive.writestr(str(COMPONENT / "binary-arm64.json"), json.dumps(metadata))
            with zipfile.ZipFile(directory / HACS_ZIP_NAME, "a") as archive:
                archive.writestr("binary-arm64.json", json.dumps(metadata))
            self.assertEqual(release_files(directory, tag, "example/project", compare_source=False), VERSION)
            (directory / "wacli-linux-arm64").write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "Arm64 release metadata does not match"):
                release_files(directory, tag, "example/project", compare_source=False)


if __name__ == "__main__":
    unittest.main()
