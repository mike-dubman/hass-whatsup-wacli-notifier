"""Install a pinned wacli release artifact into HA's persistent config."""

import hashlib
import json
import os
import platform
import tempfile
from pathlib import Path
from urllib.request import urlopen


class InstallError(Exception):
    """A safe, user-facing installation failure."""


def paths(config_dir: str) -> tuple[Path, Path]:
    """Return the binary and private store paths."""
    base = Path(config_dir) / "wacli"
    return base / "bin" / "wacli", base / "store"


def _metadata() -> dict:
    architecture = platform.machine().lower()
    filename = {
        "x86_64": "binary.json",
        "amd64": "binary.json",
        "aarch64": "binary-arm64.json",
        "arm64": "binary-arm64.json",
    }.get(architecture)
    if filename is None:
        raise InstallError(f"Unsupported Linux architecture: {architecture}")
    return json.loads(Path(__file__).with_name(filename).read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verified_metadata() -> tuple[str, str]:
    if platform.system() != "Linux":
        raise InstallError("This release supports only Linux")
    metadata = _metadata()
    url = metadata.get("url", "")
    expected = metadata.get("sha256", "")
    if not url.startswith("https://github.com/") or len(expected) != 64:
        raise InstallError("This integration release has no verified wacli artifact")
    return url, expected


def installed_binary(config_dir: str) -> Path:
    """Verify an existing binary without requiring GitHub at HA startup."""
    _url, expected = _verified_metadata()
    binary, store = paths(config_dir)
    if store.is_symlink() or not store.is_dir() or store.stat().st_mode & 0o077:
        raise InstallError("wacli store is missing or not private (require mode 0700)")
    if binary.is_symlink() or not binary.is_file() or _sha256(binary) != expected:
        raise InstallError("wacli binary is missing or its checksum changed")
    if binary.stat().st_mode & 0o077:
        raise InstallError("wacli binary is not private; require mode 0700")
    if not binary.stat().st_mode & 0o100:
        raise InstallError("wacli binary is not executable")
    return binary


def ensure_binary(config_dir: str) -> Path:
    """Download only an artifact pinned in the integration release."""
    url, expected = _verified_metadata()
    binary, store = paths(config_dir)
    binary.parent.mkdir(parents=True, exist_ok=True)
    if store.is_symlink() or binary.is_symlink():
        raise InstallError("wacli paths must not be symbolic links")
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    if store.stat().st_mode & 0o077:
        raise InstallError("wacli store is not private; require mode 0700")
    if binary.exists() and _sha256(binary) == expected:
        return installed_binary(config_dir)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=binary.parent, prefix=".wacli-", delete=False) as target:
            temporary_path = Path(target.name)
            with urlopen(url, timeout=30) as response:
                if response.geturl().split(":", 1)[0] != "https":
                    raise InstallError("Artifact download redirected away from HTTPS")
                size = 0
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > 64 * 1024 * 1024:
                        raise InstallError("Artifact exceeds 64 MiB")
                    target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
        if _sha256(temporary_path) != expected:
            raise InstallError("wacli artifact checksum mismatch")
        os.chmod(temporary_path, 0o700)
        os.replace(temporary_path, binary)
    except OSError as exc:
        raise InstallError("Could not download or install wacli in the Home Assistant configuration directory") from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return binary
