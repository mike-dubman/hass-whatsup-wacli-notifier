"""Bounded media staging for the WhatsApp-specific send action."""

import asyncio
from contextlib import asynccontextmanager
import http.client
import ipaddress
import mimetypes
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import stat
import tempfile
import time
from urllib.parse import urlsplit

MAX_MEDIA_BYTES = 20 * 1024 * 1024
PRIVATE_NETWORKS = tuple(ipaddress.ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))


class MediaError(ValueError):
    """Media input is not safe or cannot be prepared."""


def safe_filename(value: str) -> str:
    """Keep a display filename, not a path or a control sequence."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 120
            or value in (".", "..") or any(char in value for char in "/\\\x00\r\n")
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise MediaError("Invalid media filename")
    return value


def _private_lan(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in network for network in PRIVATE_NETWORKS)


def validate_allowed_host(value: str) -> str:
    """Accept only a private IP or a single exact DNS hostname."""
    host = value.strip().lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (len(host) > 253 or len(labels) < 2 or host.endswith(".")
                or host == "localhost" or host.endswith(".localhost")
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in labels)):
            raise MediaError("Invalid private media host") from None
    else:
        if not _private_lan(address):
            raise MediaError("Media host must be a private-LAN address")
    return host


def _url_target(url: str, allowed_hosts: list[str]) -> tuple[str, str, int, str, str, str]:
    """Resolve once and pin the destination; reject unsafe URL forms."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
    except ValueError as exc:
        raise MediaError("Invalid media URL") from exc
    if (parsed.scheme not in ("http", "https") or not host or parsed.username is not None
            or parsed.password is not None or parsed.fragment or host.endswith(".")):
        raise MediaError("Media URL must be a direct HTTP(S) URL without credentials")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise MediaError("Invalid media URL port") from exc
    host = host.lower()
    allow_private = host in allowed_hosts
    if parsed.scheme == "http" and not allow_private:
        raise MediaError("Public media URLs must use HTTPS")
    try:
        addresses = {
            ipaddress.ip_address(item[4][0])
            for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as exc:
        raise MediaError("Could not resolve media URL host") from exc
    if not addresses or any(
        not (_private_lan(address) if allow_private else address.is_global)
        for address in addresses
    ):
        raise MediaError("Media URL host resolves to a disallowed address")
    address = str(sorted(addresses, key=str)[0])
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    filename = safe_filename(Path(parsed.path).name or "media")
    return parsed.scheme, host, port, address, path, filename


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, address: str, port: int) -> None:
        super().__init__(host, port, timeout=10)
        self._address = address

    def connect(self) -> None:
        self.sock = socket.create_connection((self._address, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str, port: int) -> None:
        super().__init__(host, port, timeout=10, context=ssl.create_default_context())
        self._address = address

    def connect(self) -> None:
        raw = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def download_url(url: str, allowed_hosts: list[str], target: Path) -> str:
    """Fetch without proxies or redirects, streaming no more than 20 MiB."""
    scheme, host, port, address, path, filename = _url_target(url, allowed_hosts)
    connection = (
        _PinnedHTTPSConnection(host, address, port) if scheme == "https"
        else _PinnedHTTPConnection(host, address, port)
    )
    deadline = time.monotonic() + 30
    try:
        connection.request("GET", path, headers={"Accept": "*/*", "User-Agent": "HA-wacli-notify"})
        response = connection.getresponse()
        if response.status != 200:
            raise MediaError("Media URL did not return a direct successful response")
        length = response.getheader("Content-Length")
        if length is not None and (not length.isdecimal() or int(length) > MAX_MEDIA_BYTES):
            raise MediaError("Media URL exceeds the size limit")
        size = 0
        with target.open("wb") as output:
            while True:
                if time.monotonic() > deadline:
                    raise MediaError("Media URL download timed out")
                chunk = response.read(min(64 * 1024, MAX_MEDIA_BYTES - size + 1))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_MEDIA_BYTES:
                    raise MediaError("Media URL exceeds the size limit")
                output.write(chunk)
        if size == 0:
            raise MediaError("Media URL returned an empty file")
        return filename
    except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
        raise MediaError("Could not download media URL") from exc
    finally:
        connection.close()


def copy_file(source: Path, target: Path) -> str:
    """Copy a regular file through a strict size bound."""
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as input_file:
            if not stat.S_ISREG(os.fstat(input_file.fileno()).st_mode):
                raise MediaError("Media source is not a regular file")
            with target.open("wb") as output:
                size = 0
                while chunk := input_file.read(64 * 1024):
                    size += len(chunk)
                    if size > MAX_MEDIA_BYTES:
                        raise MediaError("Media source exceeds the size limit")
                    output.write(chunk)
                if size == 0:
                    raise MediaError("Media source is empty")
    except OSError as exc:
        raise MediaError("Could not read media source") from exc
    return safe_filename(source.name)


def write_bytes(content: bytes, mime_type: str, target: Path) -> str:
    if not content or len(content) > MAX_MEDIA_BYTES:
        raise MediaError("Media source is empty or exceeds the size limit")
    target.write_bytes(content)
    extension = mimetypes.guess_extension(mime_type.split(";", 1)[0]) or ""
    return safe_filename("media" + extension)


@asynccontextmanager
async def staged_media(hass, source: str, allowed_hosts: list[str]):
    """Yield a private staged file and remove it even when sending fails."""
    base = Path(hass.config.config_dir) / "wacli" / "tmp"

    def make_temp() -> Path:
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        if base.is_symlink() or base.stat().st_mode & 0o077:
            raise MediaError("Private media staging directory is unsafe")
        return Path(tempfile.mkdtemp(prefix="send-", dir=base))

    folder = await hass.async_add_executor_job(make_temp)
    target = folder / "upload"
    try:
        if source.startswith(("http://", "https://")):
            filename = await hass.async_add_executor_job(download_url, source, allowed_hosts, target)
        elif source.startswith("media-source://"):
            from homeassistant.components.media_source import (
                MediaSourceError, async_get_media_image, async_resolve_media,
            )

            try:
                image = await async_get_media_image(hass, source)
                if image is not None:
                    filename = await hass.async_add_executor_job(
                        write_bytes, image.content, image.mime_type, target
                    )
                else:
                    media = await async_resolve_media(hass, source, None)
                    if media.path is None:
                        raise MediaError("Media source has no local file")
                    filename = await hass.async_add_executor_job(copy_file, Path(media.path), target)
            except MediaSourceError as exc:
                raise MediaError("Could not resolve Home Assistant media source") from exc
        else:
            path = await hass.async_add_executor_job(Path(source).resolve, True)
            if not hass.config.is_allowed_path(str(path)):
                raise MediaError("Local media path is not allowed by Home Assistant")
            filename = await hass.async_add_executor_job(copy_file, path, target)
        staged = folder / safe_filename(filename)
        await hass.async_add_executor_job(target.rename, staged)
        yield staged, filename
    finally:
        await hass.async_add_executor_job(shutil.rmtree, folder)
