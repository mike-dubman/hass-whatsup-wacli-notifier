"""Tests for date-based integration releases."""

import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "package_release", ROOT / "scripts/package_release.py"
)
package_release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package_release)


class ReleaseTests(unittest.TestCase):
    def test_source_manifest_uses_calendar_version(self):
        manifest = json.loads(
            (ROOT / "custom_components/wacli_notify/manifest.json").read_text(encoding="utf-8")
        )
        version = manifest["version"]
        self.assertEqual(package_release.version_from_tag(f"v{version}"), version)

    def test_marketplace_source_install_metadata(self):
        hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
        manifest = json.loads(
            (ROOT / "custom_components/wacli_notify/manifest.json").read_text(encoding="utf-8")
        )
        metadata = json.loads(
            (ROOT / "custom_components/wacli_notify/binary.json").read_text(encoding="utf-8")
        )
        self.assertFalse(hacs.get("zip_release", False))
        self.assertNotIn("filename", hacs)
        self.assertFalse(hacs.get("hide_default_branch", False))
        self.assertEqual(manifest["codeowners"], ["@mike-dubman"])
        self.assertEqual(metadata["version"], manifest["version"])
        self.assertTrue(
            metadata["url"].startswith(
                "https://github.com/mike-dubman/hass-whatsup-wacli-notifier/releases/download/"
            )
        )
        self.assertRegex(metadata["sha256"], r"^[0-9a-f]{64}$")

    def test_date_tag(self):
        self.assertEqual(package_release.version_from_tag("v2026.12.24"), "2026.12.24")
        for tag in ("0.1.0", "2026.12.24", "v2026.2.24", "v2026.02.30", "v2026.12.24-extra"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                package_release.version_from_tag(tag)

    def test_beta_tag(self):
        sha = "a" * 40
        tag = "v2026.12.24-beta.pr12.gaaaaaaaaaaaa.r345"
        self.assertEqual(package_release.beta_tag("2026.12.24", 12, sha, 345), tag)
        self.assertEqual(package_release.version_from_tag(tag, "beta"), "2026.12.24")
        self.assertEqual(
            package_release.version_from_tag("v2026.12.24-pr12-345", "beta"),
            "2026.12.24",
        )
        for tag in (
            "v2026.12.24", "v2026.12.24-pr0-345", "v2026.12.24-pr12-0",
            "v2026.12.24-beta.pr12.gzzzzzzzzzzzz.r345",
            "v2026.12.24-beta.pr12.gaaaaaaaaaaaa.r0",
        ):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                package_release.version_from_tag(tag, "beta")
        with self.assertRaises(ValueError):
            package_release.beta_tag("2026.12.24", 12, "not-a-sha", 345)

    def test_release_package_has_matching_version_and_binary_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            component = root / "custom_components/wacli_notify"
            component.mkdir(parents=True)
            (component / "manifest.json").write_text(json.dumps({"version": "2026.12.24"}))
            digest = hashlib.sha256(b"binary").hexdigest()
            source_metadata = {
                "version": "2026.12.24",
                "url": "https://github.com/example/project/releases/download/v2026.12.24-pr1-1/wacli-linux-amd64",
                "sha256": digest,
            }
            (component / "binary.json").write_text(json.dumps(source_metadata))
            translations = component / "translations"
            translations.mkdir()
            (translations / "en.json").write_text("{}")
            (root / "dist").mkdir()
            (root / "dist/wacli-linux-amd64").write_bytes(b"binary")
            (root / "LICENSE").write_text("sample MIT license", encoding="utf-8")
            previous = Path.cwd()
            try:
                os.chdir(root)
                with patch.dict(
                    os.environ, {"TAG": "v2026.12.24", "REPOSITORY": "example/project"}
                ):
                    package_release.main()
                with zipfile.ZipFile(root / "dist/hass-whatsup-wacli-notifier.zip") as archive:
                    manifest = json.loads(
                        archive.read("custom_components/wacli_notify/manifest.json")
                    )
                    metadata = json.loads(
                        archive.read("custom_components/wacli_notify/binary.json")
                    )
                    license_text = archive.read("custom_components/wacli_notify/LICENSE")
                self.assertEqual(manifest["version"], "2026.12.24")
                self.assertEqual(metadata["version"], "2026.12.24")
                self.assertEqual(license_text, b"sample MIT license")
                self.assertIn("/v2026.12.24/", metadata["url"])
                with zipfile.ZipFile(root / "dist/wacli_notify-hacs.zip") as archive:
                    self.assertIn("manifest.json", archive.namelist())
                    self.assertIn("binary.json", archive.namelist())
                    self.assertIn("translations/en.json", archive.namelist())
                    self.assertEqual(archive.read("LICENSE"), b"sample MIT license")
                    self.assertEqual(json.loads(archive.read("binary.json")), metadata)
                with patch.dict(
                    os.environ, {"TAG": "v2026.12.25", "REPOSITORY": "example/project"}
                ):
                    with self.assertRaisesRegex(ValueError, "match"):
                        package_release.main()
                source_metadata["sha256"] = "0" * 64
                (component / "binary.json").write_text(json.dumps(source_metadata))
                with patch.dict(
                    os.environ, {"TAG": "v2026.12.24", "REPOSITORY": "example/project"}
                ):
                    with self.assertRaisesRegex(ValueError, "Source binary metadata"):
                        package_release.main()
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
