"""Package an integration ZIP with metadata for its matching static binary."""

import hashlib
import json
import os
import pathlib
import re
import zipfile
from datetime import date

BINARIES = {"amd64": "binary.json", "arm64": "binary-arm64.json"}


def version_from_tag(tag: str, channel: str = "stable") -> str:
    """Require a dated stable tag or a PR beta tag for the chosen channel."""
    if channel not in ("stable", "beta"):
        raise ValueError("Release channel must be stable or beta")
    suffix = (
        r"(?:-beta\.pr[1-9]\d*\.g[0-9a-f]{12}\.r[1-9]\d*|-pr[1-9]\d*-[1-9]\d*)"
        if channel == "beta" else ""
    )
    match = re.fullmatch(rf"v(\d{{4}})\.(\d{{2}})\.(\d{{2}}){suffix}", tag)
    if match is None:
        raise ValueError("Release tag does not match its channel's YYYY.MM.DD format")
    year, month, day = map(int, match.groups())
    date(year, month, day)
    return f"{year:04d}.{month:02d}.{day:02d}"


def beta_tag(version: str, pr_number: int, commit_sha: str, run_id: int) -> str:
    """Name a beta with its PR, source commit, and unique workflow run."""
    if pr_number < 1 or run_id < 1 or not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        raise ValueError("Invalid beta PR, commit, or run")
    tag = f"v{version}-beta.pr{pr_number}.g{commit_sha[:12]}.r{run_id}"
    version_from_tag(tag, "beta")
    return tag


def main() -> None:
    tag = os.environ["TAG"]
    version = version_from_tag(tag, os.environ.get("RELEASE_CHANNEL", "stable"))
    repository = os.environ["REPOSITORY"]
    component = pathlib.Path("custom_components/wacli_notify")
    manifest = json.loads((component / "manifest.json").read_text(encoding="utf-8"))
    if manifest["version"] != version:
        raise ValueError("Release tag must match the integration manifest version")
    metadata = {}
    for architecture, filename in BINARIES.items():
        binary_name = f"wacli-linux-{architecture}"
        digest = hashlib.sha256((pathlib.Path("dist") / binary_name).read_bytes()).hexdigest()
        source = json.loads((component / filename).read_text(encoding="utf-8"))
        source_url = source.get("url", "")
        if (
            source.get("version") != version
            or source.get("sha256") != digest
            or not source_url.startswith(f"https://github.com/{repository}/releases/download/")
            or not source_url.endswith(f"/{binary_name}")
        ):
            raise ValueError(f"Source binary metadata must pin the built {architecture} binary")
        metadata[filename] = {
            "version": version,
            "url": f"https://github.com/{repository}/releases/download/{tag}/{binary_name}",
            "sha256": digest,
        }
    files = {
        str(path.relative_to(component)): (
            json.dumps(metadata[path.name]).encode() if path.name in metadata else path.read_bytes()
        )
        for path in component.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    }
    files["LICENSE"] = pathlib.Path("LICENSE").read_bytes()
    for name, prefix in (
        ("hass-whatsup-wacli-notifier.zip", f"{component}/"),
        ("wacli_notify-hacs.zip", ""),
    ):
        output = pathlib.Path("dist") / name
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for path, content in files.items():
                archive.writestr(prefix + path, content)
        with zipfile.ZipFile(output) as archive:
            if archive.testzip() is not None:
                raise RuntimeError(f"{name} failed integrity check")
            if prefix + "translations/en.json" not in archive.namelist():
                raise RuntimeError(f"{name} is missing the English HA translation")
    for filename, item in metadata.items():
        print(f"Pinned {filename} SHA-256: {item['sha256']}")


if __name__ == "__main__":
    main()
