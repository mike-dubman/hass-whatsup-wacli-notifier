"""Package an integration ZIP with metadata for its matching static binary."""

import hashlib
import json
import os
import pathlib
import re
import zipfile
from datetime import date


def version_from_tag(tag: str, channel: str = "stable") -> str:
    """Require a dated stable tag or a PR beta tag for the chosen channel."""
    suffix = r"-pr[1-9]\d*-[1-9]\d*" if channel == "beta" else ""
    if channel not in ("stable", "beta"):
        raise ValueError("Release channel must be stable or beta")
    match = re.fullmatch(rf"v(\d{{4}})\.(\d{{2}})\.(\d{{2}}){suffix}", tag)
    if match is None:
        raise ValueError("Release tag does not match its channel's YYYY.MM.DD format")
    year, month, day = map(int, match.groups())
    date(year, month, day)
    return f"{year:04d}.{month:02d}.{day:02d}"


def main() -> None:
    tag = os.environ["TAG"]
    version = version_from_tag(tag, os.environ.get("RELEASE_CHANNEL", "stable"))
    repository = os.environ["REPOSITORY"]
    binary = pathlib.Path("dist/wacli-linux-amd64")
    component = pathlib.Path("custom_components/wacli_notify")
    manifest = json.loads((component / "manifest.json").read_text(encoding="utf-8"))
    if manifest["version"] != version:
        raise ValueError("Release tag must match the integration manifest version")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    metadata = {
        "version": version,
        "url": f"https://github.com/{repository}/releases/download/{tag}/wacli-linux-amd64",
        "sha256": digest,
    }
    output = pathlib.Path("dist/hass-whatsup-wacli-notifier.zip")
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in component.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            content = path.read_bytes()
            if path.name == "binary.json":
                content = json.dumps(metadata).encode()
            archive.writestr(str(path), content)
        archive.writestr(str(component / "LICENSE"), pathlib.Path("LICENSE").read_bytes())
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Release ZIP failed integrity check")
        if "custom_components/wacli_notify/translations/en.json" not in archive.namelist():
            raise RuntimeError("Release ZIP is missing the English HA translation")
    print(f"Pinned binary SHA-256: {digest}")


if __name__ == "__main__":
    main()
