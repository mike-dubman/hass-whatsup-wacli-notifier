"""Bounded, shell-free calls to the locally installed wacli binary."""

import asyncio
import json
import re
from pathlib import Path

from .const import MAX_MESSAGE_LENGTH

GROUP_JID = re.compile(r"^[0-9]+(?:-[0-9]+)?@g\.us$")
CONTACT_JID = re.compile(r"^[1-9][0-9]{7,14}@s\.whatsapp\.net$")


class WacliError(Exception):
    """A wacli operation failed without exposing message or account data."""


class WacliAuthError(WacliError):
    """The stored WhatsApp session needs pairing again."""


def validate_group_jid(value: str) -> str:
    """Require an unambiguous WhatsApp group destination."""
    if not GROUP_JID.fullmatch(value):
        raise ValueError("Enter a WhatsApp group JID ending in @g.us")
    return value


def validate_recipient_jid(value: str) -> str:
    """Only configured WhatsApp groups and phone-number contacts may receive."""
    if not isinstance(value, str) or not (GROUP_JID.fullmatch(value) or CONTACT_JID.fullmatch(value)):
        raise ValueError("Recipient must be an approved WhatsApp group or contact JID")
    return value


def validate_message(value: str) -> str:
    """Reject unsafe text without changing WhatsApp formatting or Unicode."""
    if not isinstance(value, str):
        raise ValueError("Message must be text")
    value = value.replace("\r\n", "\n")
    if not value.strip():
        raise ValueError("Message is empty")
    if len(value) > MAX_MESSAGE_LENGTH:
        raise ValueError(f"Message exceeds {MAX_MESSAGE_LENGTH} characters")
    if any(ord(char) < 32 and char not in "\n\t" for char in value) or "\x7f" in value:
        raise ValueError("Message contains an unsupported control character")
    return value


class WacliClient:
    """One paired sender with a private store and serialized sends."""

    def __init__(self, binary: Path, store: Path) -> None:
        self.binary = binary
        self.store = store
        self._send_lock = asyncio.Lock()

    async def run(self, *args: str, timeout: float = 70) -> object:
        """Run a JSON CLI operation; never include its stderr in HA logs."""
        try:
            process = await asyncio.create_subprocess_exec(
                str(self.binary), "--store", str(self.store), "--json", *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                umask=0o077,
            )
        except OSError as exc:
            raise WacliError("wacli binary could not be started") from exc
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        except TimeoutError as exc:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.communicate()
            raise WacliError("wacli outcome unknown after timeout; do not retry automatically") from exc
        try:
            payload = stdout if process.returncode == 0 else stderr.splitlines()[-1]
            result = json.loads(payload)
        except (IndexError, ValueError, UnicodeDecodeError) as exc:
            raise WacliError("wacli returned invalid JSON") from exc
        if not isinstance(result, dict):
            raise WacliError("wacli returned an unexpected response")
        if process.returncode != 0 or result.get("success") is not True:
            error = str(result.get("error") or "").lower()
            if any(term in error for term in ("not authenticated", "session was revoked", "logged out")):
                raise WacliAuthError("WhatsApp pairing is required")
            raise WacliError("wacli operation failed; check integration diagnostics")
        return result.get("data")

    async def auth_status(self) -> dict:
        """Read the stored pairing identity without logging it."""
        data = await self.run("--read-only", "auth", "status", timeout=10)
        if not isinstance(data, dict):
            raise WacliError("wacli returned an unexpected authentication status")
        return data

    async def authenticated(self) -> bool:
        """Read the stored pairing state."""
        return (await self.auth_status()).get("authenticated") is True

    async def groups(self) -> list[dict[str, str]]:
        """Refresh group identities and return safe names and JIDs for selection."""
        await self.run("groups", "refresh", "--timeout", "20s", timeout=30)
        data = await self.run("groups", "list", "--limit", "200", timeout=10)
        if not isinstance(data, list):
            raise WacliError("wacli returned an unexpected group list")
        return [
            {"jid": item["JID"], "name": item.get("Name") or item["JID"]}
            for item in data
            if isinstance(item, dict) and isinstance(item.get("JID"), str)
            and GROUP_JID.fullmatch(item["JID"])
        ]

    async def contacts(self) -> list[dict[str, str]]:
        """Return synced phone contacts, identified by immutable JID."""
        await self.run("contacts", "refresh", timeout=30)
        data = await self.run("--read-only", "contacts", "search", "", "--limit", "200", timeout=15)
        if not isinstance(data, list):
            raise WacliError("wacli returned an unexpected contact list")
        contacts: dict[str, str] = {}
        for item in data:
            if not isinstance(item, dict) or not isinstance(item.get("JID"), str):
                continue
            phone = str(item.get("Phone") or "")
            jid = item["JID"]
            if not CONTACT_JID.fullmatch(jid) and re.fullmatch(r"[1-9][0-9]{7,14}", phone):
                jid = f"{phone}@s.whatsapp.net"
            if CONTACT_JID.fullmatch(jid):
                contacts[jid] = str(item.get("Alias") or item.get("Name") or item.get("Phone") or jid)
        return [{"jid": jid, "name": name} for jid, name in contacts.items()]

    async def send(self, group_jid: str, message: str) -> str:
        """Return a server-accepted message ID, not a delivery receipt."""
        validate_recipient_jid(group_jid)
        message = validate_message(message)
        async with self._send_lock:
            data = await self.run(
                "send", "text", "--to", group_jid, "--message", message,
                "--no-preview", timeout=70,
            )
        if not isinstance(data, dict) or data.get("sent") is not True or not data.get("id"):
            raise WacliError("wacli did not confirm server acceptance")
        return str(data["id"])

    async def send_file(
        self, recipient_jid: str, path: Path, caption: str, mode: str, filename: str
    ) -> str:
        """Send one staged file; an ambiguous timeout must not be retried."""
        validate_recipient_jid(recipient_jid)
        if mode not in ("auto", "image", "video", "audio", "document"):
            raise ValueError("Unsupported WhatsApp media mode")
        if caption:
            caption = validate_message(caption)
        from .media import safe_filename

        filename = safe_filename(filename)
        async with self._send_lock:
            data = await self.run(
                "send", "file", "--to", recipient_jid, "--file", str(path),
                "--filename", filename, "--caption", caption, "--as", mode,
                "--max-size-mb", "20", timeout=120,
            )
        if not isinstance(data, dict) or data.get("sent") is not True or not data.get("id"):
            raise WacliError("wacli did not confirm media acceptance")
        return str(data["id"])
