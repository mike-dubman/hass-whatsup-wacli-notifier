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
    def test_official_amd64_build_passes_architecture_into_container(self):
        workflow = (ROOT / ".github/workflows/official-release.yml").read_text(encoding="utf-8")
        build_script = (ROOT / "scripts/build_static.sh").read_text(encoding="utf-8")
        self.assertIn("- name: Rebuild pinned binary from merged source\n        env:\n          WACLI_ARCH: amd64", workflow)
        self.assertIn("WACLI_ARCH=${WACLI_ARCH:-amd64}\nexport WACLI_ARCH", build_script)

    def test_official_release_packages_both_binaries_before_approval(self):
        workflow = (ROOT / ".github/workflows/official-release.yml").read_text(encoding="utf-8")
        prepare, publish = workflow.split("\n  publish:\n", 1)
        self.assertIn("\n  prepare:\n", prepare)
        self.assertIn("cp dist/beta/wacli-linux-arm64 dist/wacli-linux-arm64", prepare)
        self.assertIn("python3 scripts/package_release.py", prepare)
        self.assertIn("dist/wacli-linux-arm64", prepare)
        self.assertNotIn("environment: official-release", prepare)
        self.assertIn("environment: official-release", publish)
        self.assertIn("name: official-release-bundle", publish)
        self.assertIn("gh release create \"$TAG\" dist/wacli-linux-amd64 dist/wacli-linux-arm64", publish)
        self.assertIn('test "$(git rev-parse origin/main)" = "$GITHUB_SHA"', publish)
        self.assertIn('git diff --quiet "$MERGE_SHA" "$GITHUB_SHA" -- custom_components/wacli_notify CHANGELOG.md', publish)
        self.assertIn('--target "$GITHUB_SHA"', publish)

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
        self.assertFalse(hacs.get("zip_release", False))
        self.assertNotIn("filename", hacs)
        self.assertFalse(hacs.get("hide_default_branch", False))
        self.assertEqual(manifest["codeowners"], ["@mike-dubman"])
        for architecture, filename in (("amd64", "binary.json"), ("arm64", "binary-arm64.json")):
            metadata = json.loads(
                (ROOT / "custom_components/wacli_notify" / filename).read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["version"], manifest["version"])
            self.assertTrue(metadata["url"].startswith(
                "https://github.com/mike-dubman/hass-whatsup-wacli-notifier/releases/download/"
            ))
            self.assertTrue(metadata["url"].endswith(f"/wacli-linux-{architecture}"))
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
            source_metadata = {}
            for architecture, filename, payload in (
                ("amd64", "binary.json", b"binary"),
                ("arm64", "binary-arm64.json", b"arm binary"),
            ):
                source_metadata[filename] = {
                    "version": "2026.12.24",
                    "url": f"https://github.com/example/project/releases/download/v2026.12.24-pr1-1/wacli-linux-{architecture}",
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                (component / filename).write_text(json.dumps(source_metadata[filename]))
            translations = component / "translations"
            translations.mkdir()
            (translations / "en.json").write_text("{}")
            (root / "dist").mkdir()
            (root / "dist/wacli-linux-amd64").write_bytes(b"binary")
            (root / "dist/wacli-linux-arm64").write_bytes(b"arm binary")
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
                    metadata = {filename: json.loads(archive.read(f"custom_components/wacli_notify/{filename}"))
                                for filename in source_metadata}
                    license_text = archive.read("custom_components/wacli_notify/LICENSE")
                self.assertEqual(manifest["version"], "2026.12.24")
                self.assertEqual(license_text, b"sample MIT license")
                for filename, item in metadata.items():
                    self.assertEqual(item["version"], "2026.12.24")
                    self.assertIn("/v2026.12.24/", item["url"])
                    self.assertEqual(item["sha256"], source_metadata[filename]["sha256"])
                with zipfile.ZipFile(root / "dist/wacli_notify-hacs.zip") as archive:
                    self.assertIn("manifest.json", archive.namelist())
                    self.assertIn("binary.json", archive.namelist())
                    self.assertIn("binary-arm64.json", archive.namelist())
                    self.assertIn("translations/en.json", archive.namelist())
                    self.assertEqual(archive.read("LICENSE"), b"sample MIT license")
                    for filename, item in metadata.items():
                        self.assertEqual(json.loads(archive.read(filename)), item)
                with patch.dict(
                    os.environ, {"TAG": "v2026.12.25", "REPOSITORY": "example/project"}
                ):
                    with self.assertRaisesRegex(ValueError, "match"):
                        package_release.main()
                source_metadata["binary-arm64.json"]["sha256"] = "0" * 64
                (component / "binary-arm64.json").write_text(json.dumps(source_metadata["binary-arm64.json"]))
                with patch.dict(
                    os.environ, {"TAG": "v2026.12.24", "REPOSITORY": "example/project"}
                ):
                    with self.assertRaisesRegex(ValueError, "Source binary metadata"):
                        package_release.main()
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
