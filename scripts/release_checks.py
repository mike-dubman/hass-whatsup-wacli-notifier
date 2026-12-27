"""Validate untrusted PR artifacts before publishing or promoting a release."""

import hashlib
import json
import os
import stat
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from package_release import beta_tag, version_from_tag

COMPONENT = Path("custom_components/wacli_notify")
ZIP_NAME = "hass-whatsup-wacli-notifier.zip"
HACS_ZIP_NAME = "wacli_notify-hacs.zip"
BINARY_NAME = "wacli-linux-amd64"
ARM_BINARY_NAME = "wacli-linux-arm64"


def release_files(directory: Path, tag: str, repository: str, compare_source: bool) -> str:
    """Check paths, size, checksum and optionally the merged source tree."""
    binary = directory / BINARY_NAME
    if not binary.is_file() or not 0 < binary.stat().st_size <= 64 * 1024 * 1024:
        raise ValueError("Missing or oversized beta binary")
    if not (directory / "LICENSE.wacli").is_file():
        raise ValueError("Missing upstream license")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    arm_binary = directory / ARM_BINARY_NAME
    arm_digest = None
    if arm_binary.exists():
        if not arm_binary.is_file() or not 0 < arm_binary.stat().st_size <= 64 * 1024 * 1024:
            raise ValueError("Missing or oversized arm64 beta binary")
        arm_digest = hashlib.sha256(arm_binary.read_bytes()).hexdigest()
    with ZipFile(directory / ZIP_NAME) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or not names:
            raise ValueError("Duplicate or empty release ZIP entries")
        if sum(info.file_size for info in archive.infolist()) > 10 * 1024 * 1024:
            raise ValueError("Oversized integration ZIP")
        if any(
            not info.filename.startswith(f"{COMPONENT}/")
            or info.filename.endswith("/")
            or ".." in PurePosixPath(info.filename).parts
            or stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK
            for info in archive.infolist()
        ):
            raise ValueError("Unexpected release ZIP path")
        if archive.testzip() is not None:
            raise ValueError("Release ZIP has a corrupt entry")
        metadata_path = str(COMPONENT / "binary.json")
        arm_metadata_path = str(COMPONENT / "binary-arm64.json")
        manifest_path = str(COMPONENT / "manifest.json")
        if (
            metadata_path not in names
            or manifest_path not in names
            or str(COMPONENT / "translations/en.json") not in names
            or str(COMPONENT / "LICENSE") not in names
        ):
            raise ValueError("Release ZIP is missing metadata")
        if (arm_metadata_path in names) != (arm_digest is not None):
            raise ValueError("Arm64 binary and release metadata must be present together")
        metadata = json.loads(archive.read(metadata_path))
        manifest = json.loads(archive.read(manifest_path))
        version = version_from_tag(tag, "beta")
        if manifest["version"] != version or metadata != {
            "version": version,
            "url": f"https://github.com/{repository}/releases/download/{tag}/{BINARY_NAME}",
            "sha256": digest,
        }:
            raise ValueError("Release metadata does not match binary, repository and tag")
        if arm_digest is not None and json.loads(archive.read(arm_metadata_path)) != {
            "version": version,
            "url": f"https://github.com/{repository}/releases/download/{tag}/{ARM_BINARY_NAME}",
            "sha256": arm_digest,
        }:
            raise ValueError("Arm64 release metadata does not match binary, repository and tag")
        if compare_source:
            source_files = {
                str(path): path.read_bytes()
                for path in COMPONENT.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
            }
            source_files[str(COMPONENT / "LICENSE")] = Path("LICENSE").read_bytes()
            if set(names) != set(source_files):
                raise ValueError("Beta file list differs from merged source")
            for name, content in source_files.items():
                if name != metadata_path and archive.read(name) != content:
                    raise ValueError(f"Beta file differs from merged source: {name}")
    with ZipFile(directory / ZIP_NAME) as manual, ZipFile(directory / HACS_ZIP_NAME) as hacs:
        prefix = f"{COMPONENT}/"
        expected_names = {name.removeprefix(prefix) for name in manual.namelist()}
        hacs_names = hacs.namelist()
        if len(hacs_names) != len(set(hacs_names)) or set(hacs_names) != expected_names:
            raise ValueError("HACS ZIP file list differs from manual release")
        if any(
            name.endswith("/")
            or name.startswith("/")
            or ".." in PurePosixPath(name).parts
            or stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK
            for info in hacs.infolist()
            for name in (info.filename,)
        ):
            raise ValueError("Unexpected HACS ZIP path")
        if hacs.testzip() is not None:
            raise ValueError("HACS ZIP has a corrupt entry")
        for name in expected_names:
            if hacs.read(name) != manual.read(prefix + name):
                raise ValueError(f"HACS ZIP differs from manual release: {name}")
    return version


def check_beta(candidate_path: Path, event_path: Path, pr_path: Path, directory: Path) -> dict:
    """Bind the artifact to the completed run and the current open PR head."""
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    event = json.loads(event_path.read_text(encoding="utf-8"))["workflow_run"]
    pr = json.loads(pr_path.read_text(encoding="utf-8"))
    repository = os.environ["GITHUB_REPOSITORY"]
    number = candidate["pr"]
    run_id = candidate["run_id"]
    sha = candidate["sha"]
    if not isinstance(number, int) or number < 1 or not isinstance(run_id, int) or run_id < 1:
        raise ValueError("Invalid PR or run ID")
    if not isinstance(sha, str) or len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha):
        raise ValueError("Invalid PR commit SHA")
    if event["event"] != "pull_request" or event["conclusion"] != "success" or event["id"] != run_id:
        raise ValueError("Artifact is not from a successful PR run")
    if event["head_branch"] != candidate["head_ref"] or event["head_repository"]["full_name"] != candidate["head_repository"]:
        raise ValueError("Artifact does not match the workflow run source")
    associated = event.get("pull_requests") or []
    if associated and number not in [item["number"] for item in associated]:
        raise ValueError("Workflow run belongs to another PR")
    if (
        pr["number"] != number
        or pr["state"] != "open"
        or pr["base"]["ref"] != "main"
        or pr["head"]["sha"] != sha
        or pr["head"]["ref"] != candidate["head_ref"]
        or pr["head"]["repo"]["full_name"] != candidate["head_repository"]
    ):
        raise ValueError("Artifact does not match the current open PR head")
    version = candidate["version"]
    tag = beta_tag(version, number, sha, run_id)
    if release_files(directory, tag, repository, compare_source=False) != version:
        raise ValueError("Candidate version differs from release ZIP")
    return {"tag": tag, "sha": sha, "pr": number, "version": version}


def check_promotion(directory: Path, beta_tag: str) -> str:
    """Require beta code to equal merged code before repackaging it."""
    return release_files(directory, beta_tag, os.environ["GITHUB_REPOSITORY"], compare_source=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("beta", "promotion"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--tag")
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--event", type=Path)
    parser.add_argument("--pr", type=Path)
    args = parser.parse_args()
    if args.mode == "beta":
        result = check_beta(args.candidate, args.event, args.pr, args.directory)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            for key, value in result.items():
                output.write(f"{key}={value}\n")
    else:
        print(check_promotion(args.directory, args.tag))
