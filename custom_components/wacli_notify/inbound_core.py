"""Validation for signed, live WhatsApp message callbacks."""

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import stat
from datetime import datetime, timezone
from pathlib import Path

MAX_BODY_BYTES = 16 * 1024
MAX_MESSAGE_AGE_SECONDS = 600
EVENT_MESSAGE = "wacli_notify_message"
EVENT_COMMAND = "wacli_notify_command"


def webhook_secret(store: Path) -> tuple[Path, bytes]:
    """Create or read a private secret without changing store permissions."""
    if store.is_symlink() or not store.is_dir() or store.stat().st_mode & 0o077:
        raise ValueError("wacli store must be a private directory")
    path = store / "inbound_webhook_secret"
    if not path.exists() and not path.is_symlink():
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as stream:
                stream.write(secrets.token_hex(32).encode("ascii"))
    if path.is_symlink() or not path.is_file():
        raise ValueError("webhook secret must be a regular file")
    mode = path.stat().st_mode
    if not stat.S_ISREG(mode) or mode & 0o077:
        raise ValueError("webhook secret must have owner-only permissions")
    secret = path.read_bytes()
    if len(secret) != 64 or any(byte not in b"0123456789abcdef" for byte in secret):
        raise ValueError("webhook secret is invalid")
    return path, secret


def valid_signature(secret: bytes, body: bytes, signature: str | None) -> bool:
    """Verify the exact body bytes covered by wacli's HMAC header."""
    if not isinstance(signature, str) or len(signature) != 71:
        return False
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def is_loopback(value: str | None) -> bool:
    try:
        return ipaddress.ip_address(value or "").is_loopback
    except ValueError:
        return False


def normalize_message(
    body: bytes, allowed_chats: set[str], now: datetime | None = None,
    *, allow_self: bool = False,
) -> dict | None:
    """Accept only recent, inbound, configured-chat message data."""
    if len(body) > MAX_BODY_BYTES:
        return None
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("EventType", "message") != "message":
        return None
    chat = payload.get("Chat")
    sender = payload.get("SenderJID")
    message_id = payload.get("ID")
    text = payload.get("Text")
    timestamp = payload.get("Timestamp")
    if ((payload.get("FromMe") is not False and not (allow_self and payload.get("FromMe") is True))
        or not isinstance(chat, str)
        or chat not in allowed_chats or not isinstance(sender, str)
        or not 3 <= len(sender) <= 128 or "@" not in sender
        or not isinstance(message_id, str) or not 1 <= len(message_id) <= 128
        or any(ord(char) < 32 for char in message_id)
        or not isinstance(text, str) or len(text) > 4096
        or not isinstance(timestamp, str)):
        return None
    try:
        sent_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if sent_at.tzinfo is None:
        return None
    age = ((now or datetime.now(timezone.utc)) - sent_at).total_seconds()
    if age < -60 or age > MAX_MESSAGE_AGE_SECONDS:
        return None
    media = payload.get("Media")
    media_type = media.get("Type") if isinstance(media, dict) else None
    if not text and not media_type:
        return None
    return {
        "chat_jid": chat, "sender_jid": sender, "message_id": message_id,
        "timestamp": sent_at.isoformat(), "text": text,
        "media_type": str(media_type)[:32] if media_type else None,
    }


def message_key(message: dict) -> str:
    """Use a privacy-preserving stable key for duplicate suppression."""
    value = message["chat_jid"] + "\0" + message["message_id"]
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def command_from_message(message: dict, approved_chat: str, approved_sender: str) -> dict | None:
    """Authorize before parsing one of the existing Telegram-style commands."""
    if message["chat_jid"] != approved_chat or message["sender_jid"] != approved_sender:
        return None
    text = message["text"].strip()
    if not text.startswith("/") or len(text) > 512:
        return None
    command, _, args = text.partition(" ")
    if command not in ("/status", "/boiler", "/wicket", "/gate", "/test", "/loop"):
        return None
    return {**message, "command": command, "args": args.split()}
