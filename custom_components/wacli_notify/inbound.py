"""Supervised local wacli listener and signed Home Assistant event bridge."""

import asyncio
import json
import logging
import signal
from collections import deque

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .client import WacliAuthError, WacliError
from .const import (
    COMMAND_ACCESS_CONTACT, COMMAND_ACCESS_DISABLED, COMMAND_ACCESS_GROUP,
    CONF_COMMAND_SENDER_JID, CONF_TARGET_JID, CONF_TARGET_NAME, CONF_TARGET_TYPE,
    DOMAIN, TARGET_CONTACT, TARGET_GROUP, command_access_mode,
)
from .inbound_core import (
    EVENT_MESSAGE, MAX_BODY_BYTES, is_authorized_status,
    is_loopback, message_key, normalize_message, valid_signature, webhook_secret,
)

_LOGGER = logging.getLogger(__name__)
_WEBHOOK_PATH = f"/api/{DOMAIN}/inbound"
_MAX_SEEN = 2048


class WacliInboundView(HomeAssistantView):
    """Accept only locally posted, HMAC-signed wacli messages."""

    url = _WEBHOOK_PATH
    name = f"api:{DOMAIN}:inbound"
    requires_auth = False

    def __init__(self, bridge: "InboundBridge") -> None:
        self.bridge = bridge

    async def post(self, request: web.Request) -> web.Response:
        if not is_loopback(request.remote):
            return web.Response(status=403)
        if request.content_type != "application/json":
            return web.Response(status=415)
        body = await request.content.read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            return web.Response(status=413)
        if self.bridge.secret is None or not valid_signature(
            self.bridge.secret, body, request.headers.get("X-Wacli-Signature")
        ):
            return web.Response(status=401)
        await self.bridge.async_receive(body)
        return web.Response(status=204)


class InboundBridge:
    """One listener for all configured destinations sharing a sender store."""

    def __init__(
        self, hass, version: str = "unknown", name: str = "hass-whatsup-wacli-notifier"
    ) -> None:
        self.hass = hass
        self.version = version
        self.name = name
        self.secret: bytes | None = None
        self._secret_path = None
        self._entries: dict[str, object] = {}
        self._client = None
        self._task: asyncio.Task | None = None
        self._wait_task: asyncio.Task | None = None
        self._wait_chats: tuple[str, ...] = ()
        self._start_lock = asyncio.Lock()
        self._receive_lock = asyncio.Lock()
        self._seen = deque(maxlen=_MAX_SEEN)
        self._seen_set: set[str] = set()
        self._command_seen = deque(maxlen=_MAX_SEEN)
        self._command_seen_set: set[str] = set()
        self._seen_store = Store(hass, 1, f"{DOMAIN}_inbound_seen")
        self._loaded = False

    async def async_add_entry(self, entry, client) -> None:
        """Start a shared follow process after the first destination loads."""
        async with self._start_lock:
            self._entries[entry.entry_id] = entry
            self._client = client
            if not self._loaded:
                saved = await self._seen_store.async_load() or {}
                for key in saved.get("keys", []):
                    if isinstance(key, str) and len(key) == 64:
                        self._command_seen.append(key)
                self._command_seen_set = set(self._command_seen)
                self._loaded = True
            if self._task is None:
                try:
                    self._secret_path, self.secret = await self.hass.async_add_executor_job(
                        webhook_secret, client.store
                    )
                except (OSError, ValueError):
                    _LOGGER.error("WhatsApp inbound listener cannot access its private webhook secret")
                    return
                self._task = self.hass.async_create_background_task(
                    self._run(), "wacli inbound listener"
                )
            await self._update_wait_task()

    async def async_remove_entry(self, entry_id: str) -> None:
        """Leave the shared listener running until the last destination unloads."""
        async with self._start_lock:
            self._entries.pop(entry_id, None)
            await self._update_wait_task()
            if self._entries or self._task is None:
                return
            task = self._task
            self._task = None
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            self.secret = None

    async def _update_wait_task(self) -> None:
        """Restart the read-only feed when the configured chat filter changes."""
        chats = tuple(sorted({entry.data[CONF_TARGET_JID] for entry in self._entries.values()}))
        if chats == self._wait_chats and self._wait_task is not None and not self._wait_task.done():
            return
        task = self._wait_task
        self._wait_task = None
        self._wait_chats = chats
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if chats and self._task is not None:
            self._wait_task = self.hass.async_create_background_task(
                self._read_same_account_messages(chats), "wacli same-account reader"
            )

    async def _read_same_account_messages(self, chats: tuple[str, ...]) -> None:
        """Receive phone/linked-device messages, never sends from this wacli store."""
        checkpoint = None
        delay = 5
        while self._entries and self._wait_chats == chats:
            try:
                result = await self._client.wait_message(chats, checkpoint)
                checkpoint = result["next_checkpoint"]
                record = result["message"]
                if record is not None and record.get("FromMe") is True and result["local_send"] is False:
                    payload = {
                        "Chat": record.get("ChatJID"), "ID": record.get("MsgID"),
                        "SenderJID": record.get("SenderJID"), "Timestamp": record.get("Timestamp"),
                        "FromMe": True, "Text": record.get("Text") or "",
                        "Media": {"Type": record.get("MediaType")},
                    }
                    await self.async_receive(json.dumps(payload).encode(), allow_self=True)
                delay = 5
            except (WacliError, TimeoutError):
                _LOGGER.warning("WhatsApp same-account reader unavailable; retrying")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 300)

    async def async_receive(self, body: bytes, *, allow_self: bool = False) -> None:
        """Publish bounded event data only for configured chats, once per ID."""
        async with self._receive_lock:
            entries = {entry.data[CONF_TARGET_JID]: entry for entry in self._entries.values()}
            message = normalize_message(body, set(entries), allow_self=allow_self)
            if message is None:
                return
            entry = entries[message["chat_jid"]]
            key = message_key(message)
            if key in self._seen_set or key in self._command_seen_set:
                return
            status_requested = await self._authorized_status(entry, message)
            if len(self._seen) == _MAX_SEEN:
                self._seen_set.discard(self._seen[0])
            self._seen.append(key)
            self._seen_set.add(key)
            event = {**message, "entry_id": entry.entry_id}
            if status_requested:
                if len(self._command_seen) == _MAX_SEEN:
                    self._command_seen_set.discard(self._command_seen[0])
                self._command_seen.append(key)
                self._command_seen_set.add(key)
                await self._seen_store.async_save({"keys": list(self._command_seen)})
            self.hass.bus.async_fire(EVENT_MESSAGE, event)
            if status_requested:
                self.hass.async_create_background_task(
                    self._send_status(message["chat_jid"]), "wacli status reply"
                )

    async def _send_status(self, chat_jid: str) -> None:
        """Reply once with integration-owned information, not HA automation data."""
        registry = er.async_get(self.hass)
        destinations = []
        for entry in self._entries.values():
            entity_ids = sorted(
                item.entity_id
                for item in er.async_entries_for_config_entry(registry, entry.entry_id)
                if item.entity_id.startswith("notify.")
            )
            kind = {
                TARGET_GROUP: "Group", TARGET_CONTACT: "Person",
            }.get(entry.data.get(CONF_TARGET_TYPE), "Destination")
            raw_name = str(entry.data.get(CONF_TARGET_NAME) or "Unnamed")
            name = " ".join("".join(
                character if character.isprintable() else " " for character in raw_name
            ).split())[:60]
            destinations.append((kind, name, entity_ids[0] if entity_ids else "not registered"))
        destinations.sort()
        lines = [
            f"Integration: {self.name}", f"Version: {self.version}",
            f"Destinations ({len(destinations)}):",
        ]
        lines.extend(
            f"- {kind}: {name} -> {entity_id}"
            for kind, name, entity_id in destinations[:10]
        )
        if len(destinations) > 10:
            lines.append(f"... and {len(destinations) - 10} more")
        if not destinations:
            lines.append("- None configured")
        try:
            await self._client.send(chat_jid, "\n".join(lines))
        except WacliAuthError:
            _LOGGER.warning("WhatsApp status reply could not be sent; re-pairing is required")
            for entry in self._entries.values():
                entry.async_start_reauth_if_available(self.hass)
        except (WacliError, ValueError):
            _LOGGER.warning("WhatsApp status reply could not be sent")

    async def _authorized_status(self, entry, message: dict) -> bool:
        """Fail closed when the selected sender or live group membership cannot be verified."""
        if entry.data.get(CONF_TARGET_TYPE) != TARGET_GROUP:
            return False
        mode = command_access_mode(entry.options)
        if mode == COMMAND_ACCESS_DISABLED:
            return False
        group_jid = entry.data[CONF_TARGET_JID]
        if mode == COMMAND_ACCESS_CONTACT:
            approved = entry.options.get(CONF_COMMAND_SENDER_JID)
            if not isinstance(approved, str):
                return False
            return is_authorized_status(message, group_jid, approved)
        if mode != COMMAND_ACCESS_GROUP:
            return False
        if not is_authorized_status(message, group_jid, message["sender_jid"]) or self._client is None:
            return False
        try:
            members = await self._client.group_members(group_jid)
        except WacliAuthError:
            entry.async_start_reauth_if_available(self.hass)
            _LOGGER.warning("WhatsApp group membership unavailable; status request rejected")
            return False
        except WacliError:
            _LOGGER.warning("WhatsApp group membership unavailable; status request rejected")
            return False
        return message["sender_jid"] in members

    async def _run(self) -> None:
        """Restart unexpected exits with backoff and stop cleanly on unload."""
        delay = 5
        while self._entries:
            process = None
            logged_out = False
            try:
                process = await asyncio.create_subprocess_exec(
                    str(self._client.binary), "--store", str(self._client.store), "--events",
                    "sync", "--follow", "--max-reconnect", "5m",
                    "--max-messages", "50000", "--max-db-size", "500MB",
                    "--presence-mode", "quiet", "--webhook",
                    f"http://127.0.0.1:{getattr(self.hass.http, 'server_port', 8123)}{_WEBHOOK_PATH}",
                    "--webhook-allow-private", "--webhook-secret-file", str(self._secret_path),
                    "--webhook-events", "message",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    umask=0o077,
                )
                assert process.stderr is not None
                while line := await process.stderr.readline():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get("event") == "logged_out":
                        logged_out = True
                await process.wait()
                if logged_out:
                    _LOGGER.warning("WhatsApp session logged out; re-pairing is required")
                    for entry in self._entries.values():
                        entry.async_start_reauth_if_available(self.hass)
                    return
                _LOGGER.warning("WhatsApp inbound listener stopped; retrying")
            except OSError:
                _LOGGER.warning("WhatsApp inbound listener could not start; retrying")
            finally:
                if process is not None and process.returncode is None:
                    try:
                        process.send_signal(signal.SIGINT)
                    except ProcessLookupError:
                        pass
                    try:
                        await asyncio.wait_for(process.wait(), timeout=10)
                    except TimeoutError:
                        process.kill()
                        await process.wait()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)
