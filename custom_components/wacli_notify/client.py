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
        try:
            await self.run("groups", "refresh", "--timeout", "20s", timeout=30)
        except WacliError:
            pass  # A running follow process owns the store; use its synced cache.
        data = await self.run("--read-only", "groups", "list", "--limit", "200", timeout=10)
        if not isinstance(data, list):
            raise WacliError("wacli returned an unexpected group list")
        return [
            {"jid": item["JID"], "name": item.get("Name") or item["JID"]}
            for item in data
            if isinstance(item, dict) and isinstance(item.get("JID"), str)
            and GROUP_JID.fullmatch(item["JID"])
        ]

    async def group_members(self, group_jid: str) -> set[str]:
        """Fetch current membership live; a stale local snapshot is not authorization."""
        validate_group_jid(group_jid)
        data = await self.run("groups", "info", "--jid", group_jid, timeout=3)
        if not isinstance(data, dict) or data.get("JID") != group_jid:
            raise WacliError("Could not verify current WhatsApp group membership")
        participants = data.get("Participants")
        if not isinstance(participants, list) or not participants:
            raise WacliError("Could not verify current WhatsApp group membership")
        count = data.get("ParticipantCount")
        if count is not None and (type(count) is not int or count != len(participants)):
            raise WacliError("WhatsApp group membership response is incomplete")
        members: set[str] = set()
        for participant in participants:
            if not isinstance(participant, dict):
                raise WacliError("WhatsApp group membership response is invalid")
            identities = set()
            for field in ("JID", "LID", "PhoneNumber"):
                value = participant.get(field)
                if isinstance(value, str) and (
                    CONTACT_JID.fullmatch(value) or re.fullmatch(r"[0-9]+@lid", value)
                ):
                    identities.add(value)
            if not identities:
                raise WacliError("WhatsApp group membership response is invalid")
            members.update(identities)
        return members

    async def wait_message(self, chats: tuple[str, ...], checkpoint: str | None) -> dict:
        """Read the next non-local send without taking the sync writer lock."""
        if not chats or any(not isinstance(chat, str) or "@" not in chat for chat in chats):
            raise ValueError("At least one configured chat is required")
        args = [
            str(self.binary), "--store", str(self.store), "--read-only", "--json",
            "--timeout", "30s", "messages", "wait", "--exclude-local-sends",
        ]
        for chat in chats:
            args.extend(("--chat", chat))
        if checkpoint is not None:
            args.extend(("--after", checkpoint))
        try:
            process = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                umask=0o077,
            )
        except OSError as exc:
            raise WacliError("wacli message reader could not start") from exc
        try:
            stdout, _stderr = await asyncio.wait_for(process.communicate(), 35)
        except (asyncio.CancelledError, TimeoutError):
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.communicate()
            raise
        if process.returncode not in (0, 3):
            raise WacliError("wacli message reader failed")
        try:
            result = json.loads(stdout)
        except (ValueError, UnicodeDecodeError) as exc:
            raise WacliError("wacli message reader returned invalid JSON") from exc
        data = result.get("data") if isinstance(result, dict) and result.get("success") is True else None
        if (not isinstance(data, dict) or not isinstance(data.get("next_checkpoint"), str)
            or not data["next_checkpoint"] or type(data.get("local_send")) is not bool
            or (data.get("message") is not None and not isinstance(data["message"], dict))
            or (process.returncode == 3 and data.get("message") is not None)):
            raise WacliError("wacli message reader returned an unexpected response")
        return data

    async def contacts(self) -> list[dict[str, str]]:
        """Return synced phone contacts, identified by immutable JID."""
        try:
            await self.run("contacts", "refresh", timeout=30)
        except WacliError:
            pass  # A running follow process owns the store; use its synced cache.
        return await self.synced_contacts()

    async def synced_contacts(self) -> list[dict[str, str]]:
        """Read existing contacts without competing with a running sync writer."""
        data = await self.run("--read-only", "contacts", "search", "@", "--limit", "5000", timeout=15)
        if not isinstance(data, list):
            raise WacliError("wacli returned an unexpected contact list")
        contacts: dict[str, str] = {}
        for item in data:
            if not isinstance(item, dict):
                continue
            jid = item.get("jid") or item.get("JID")
            if not isinstance(jid, str):
                continue
            phone = str(item.get("phone") or item.get("Phone") or "")
            if not CONTACT_JID.fullmatch(jid) and re.fullmatch(r"[1-9][0-9]{7,14}", phone):
                jid = f"{phone}@s.whatsapp.net"
            if CONTACT_JID.fullmatch(jid):
                contacts[jid] = str(
                    item.get("alias") or item.get("Alias") or item.get("name")
                    or item.get("Name") or phone or jid
                )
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
