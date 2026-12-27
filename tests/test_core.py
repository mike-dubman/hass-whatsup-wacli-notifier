"""Tests for the HA-independent sender and binary installer."""

import asyncio
import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "wacli_notify"
PACKAGE = types.ModuleType("wacli_notify")
PACKAGE.__path__ = [str(ROOT)]
sys.modules[PACKAGE.__name__] = PACKAGE


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"wacli_notify.{name}", ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


constants = load("const")
client = load("client")
installer = load("installer")
media = load("media")
inbound_core = load("inbound_core")


class FakeProcess:
    def __init__(self, body: dict, returncode: int = 0) -> None:
        self.body = body
        self.returncode = returncode
        self.killed = False

    async def communicate(self):
        data = json.dumps(self.body).encode()
        return (data, b"") if self.returncode == 0 else (b"", data)

    def kill(self):
        self.killed = True


class ClientTests(unittest.IsolatedAsyncioTestCase):
    def test_command_access_defaults_do_not_widen_legacy_entries(self):
        self.assertEqual(constants.command_access_mode({}), "disabled")
        self.assertEqual(constants.command_access_mode({"command_sender_jid": "12345678@s.whatsapp.net"}), "contact")
        self.assertEqual(constants.command_access_mode({"command_access": "group_members"}), "group_members")
        self.assertEqual(constants.command_access_mode({
            "command_access": "disabled", "command_sender_jid": "12345678@s.whatsapp.net"
        }), "disabled")
        self.assertEqual(constants.command_access_mode({
            "command_access": "unexpected", "command_sender_jid": "12345678@s.whatsapp.net"
        }), "disabled")

    def test_text_validation_preserves_unicode_and_format(self):
        self.assertEqual(client.validate_message("שלום *bold*\r\nnext"), "שלום *bold*\nnext")
        for value in ("", " \n", "bad\x00char", "x" * 4097):
            with self.subTest(value=value[:8]), self.assertRaises(ValueError):
                client.validate_message(value)

    def test_group_jid_formats(self):
        self.assertEqual(client.validate_group_jid("123-456@g.us"), "123-456@g.us")
        with self.assertRaises(ValueError):
            client.validate_group_jid("123@s.whatsapp.net")
        self.assertEqual(client.validate_recipient_jid("12345678@s.whatsapp.net"), "12345678@s.whatsapp.net")
        for jid in ("123@lid", "123@s.whatsapp.net", "name@s.whatsapp.net"):
            with self.subTest(jid=jid), self.assertRaises(ValueError):
                client.validate_recipient_jid(jid)

    async def test_send_uses_one_fixed_argument_and_checks_ack(self):
        process = FakeProcess({"success": True, "data": {"sent": True, "id": "accepted"}})
        with patch.object(client.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)) as start:
            result = await client.WacliClient(Path("/bin/wacli"), Path("/store")).send(
                "123@g.us", "text; no shell"
            )
        self.assertEqual(result, "accepted")
        args = start.call_args.args
        self.assertEqual(args[args.index("--message") + 1], "text; no shell")
        self.assertIn("--no-preview", args)

    async def test_failed_ack_is_not_success(self):
        process = FakeProcess({"success": True, "data": {"sent": False}})
        with patch.object(client.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)):
            with self.assertRaises(client.WacliError):
                await client.WacliClient(Path("/bin/wacli"), Path("/store")).send("123@g.us", "test")

    async def test_revoked_session_is_classified(self):
        process = FakeProcess({"success": False, "error": "WhatsApp session was revoked"}, 1)
        with patch.object(client.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)):
            with self.assertRaises(client.WacliAuthError):
                await client.WacliClient(Path("/bin/wacli"), Path("/store")).send("123@g.us", "test")

    async def test_group_list_uses_upstream_json_fields(self):
        sender = client.WacliClient(Path("/bin/wacli"), Path("/store"))
        sender.run = AsyncMock(side_effect=[{}, [{"JID": "123@g.us", "Name": "Home"}]])
        self.assertEqual(await sender.groups(), [{"jid": "123@g.us", "name": "Home"}])

    async def test_live_group_membership_accepts_phone_and_lid_identities(self):
        sender = client.WacliClient(Path("/bin/wacli"), Path("/store"))
        sender.run = AsyncMock(return_value={
            "JID": "123@g.us", "ParticipantCount": 1,
            "Participants": [{"JID": "999@lid", "PhoneNumber": "12345678@s.whatsapp.net"}],
        })
        self.assertEqual(await sender.group_members("123@g.us"), {
            "999@lid", "12345678@s.whatsapp.net"
        })
        sender.run.assert_awaited_once_with("groups", "info", "--jid", "123@g.us", timeout=3)
        sender.run = AsyncMock(return_value={"JID": "123@g.us", "Participants": []})
        with self.assertRaises(client.WacliError):
            await sender.group_members("123@g.us")
        sender.run = AsyncMock(return_value={
            "JID": "123@g.us", "ParticipantCount": "1",
            "Participants": [{"JID": "999@lid"}],
        })
        with self.assertRaises(client.WacliError):
            await sender.group_members("123@g.us")
        sender.run = AsyncMock(return_value={
            "JID": "123@g.us", "ParticipantCount": 2,
            "Participants": [{"JID": "999@lid"}],
        })
        with self.assertRaises(client.WacliError):
            await sender.group_members("123@g.us")

    async def test_message_wait_excludes_local_sends_and_accepts_timeout_checkpoint(self):
        sender = client.WacliClient(Path("/bin/wacli"), Path("/store"))
        data = {"success": True, "data": {
            "local_send": False, "message": None, "next_checkpoint": "checkpoint-1",
        }}
        process = types.SimpleNamespace(
            returncode=3,
            communicate=AsyncMock(return_value=(json.dumps(data).encode(), b"timeout")),
        )
        with patch.object(client.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)) as start:
            self.assertEqual(
                await sender.wait_message(("123@g.us",), None), data["data"]
            )
        self.assertIn("--exclude-local-sends", start.call_args.args)
        self.assertIn("--read-only", start.call_args.args)
        data["data"]["local_send"] = None
        process.returncode = 0
        process.communicate.return_value = (json.dumps(data).encode(), b"")
        with patch.object(client.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)):
            with self.assertRaises(client.WacliError):
                await sender.wait_message(("123@g.us",), "checkpoint-1")

    async def test_contact_list_uses_synced_phone_identity(self):
        sender = client.WacliClient(Path("/bin/wacli"), Path("/store"))
        sender.run = AsyncMock(side_effect=[{}, [
            {"JID": "12345678@s.whatsapp.net", "Name": "Dan"},
            {"JID": "900@lid", "Phone": "87654321", "Alias": "Guest"},
            {"JID": "123@g.us", "Name": "Group"},
        ]])
        self.assertEqual(await sender.contacts(), [
            {"jid": "12345678@s.whatsapp.net", "name": "Dan"},
            {"jid": "87654321@s.whatsapp.net", "name": "Guest"},
        ])

    async def test_contact_picker_uses_cache_when_follow_holds_writer_lock(self):
        sender = client.WacliClient(Path("/bin/wacli"), Path("/store"))
        sender.run = AsyncMock(side_effect=[
            client.WacliError("store busy"),
            [{"JID": "12345678@s.whatsapp.net", "Name": "Dan"}],
        ])
        self.assertEqual(await sender.contacts(), [
            {"jid": "12345678@s.whatsapp.net", "name": "Dan"}
        ])

    async def test_synced_contacts_does_not_refresh_while_listener_owns_store(self):
        sender = client.WacliClient(Path("/bin/wacli"), Path("/store"))
        sender.run = AsyncMock(return_value=[
            {"jid": "12345678@s.whatsapp.net", "name": "Dan", "phone": "12345678"}
        ])
        self.assertEqual(await sender.synced_contacts(), [
            {"jid": "12345678@s.whatsapp.net", "name": "Dan"}
        ])
        sender.run.assert_awaited_once_with(
            "--read-only", "contacts", "search", "@", "--limit", "5000", timeout=15
        )

    async def test_send_file_uses_fixed_recipient_and_bounded_upload(self):
        process = FakeProcess({"success": True, "data": {"sent": True, "id": "media-id"}})
        with patch.object(client.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)) as start:
            result = await client.WacliClient(Path("/bin/wacli"), Path("/store")).send_file(
                "12345678@s.whatsapp.net", Path("/tmp/media.jpg"), "*caption*", "image", "media.jpg"
            )
        self.assertEqual(result, "media-id")
        args = start.call_args.args
        self.assertEqual(args[args.index("--as") + 1], "image")
        self.assertEqual(args[args.index("--max-size-mb") + 1], "20")
        self.assertEqual(args[args.index("--to") + 1], "12345678@s.whatsapp.net")
        with self.assertRaises(ValueError):
            await client.WacliClient(Path("/bin/wacli"), Path("/store")).send_file(
                "123@g.us", Path("/tmp/media.jpg"), "", "document", "../secrets"
            )

    async def test_auth_status_is_read_only_while_pairing_holds_store(self):
        process = FakeProcess({"success": True, "data": {"authenticated": True}})
        with patch.object(client.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)) as start:
            self.assertTrue(await client.WacliClient(Path("/bin/wacli"), Path("/store")).authenticated())
        self.assertIn("--read-only", start.call_args.args)

    async def test_timeout_does_not_retry(self):
        process = FakeProcess({"success": True, "data": {"sent": True, "id": "late"}})
        async def timeout(awaitable, _seconds):
            awaitable.close()
            raise TimeoutError

        with patch.object(client.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)) as start, patch.object(
            client.asyncio, "wait_for", timeout
        ):
            with self.assertRaisesRegex(client.WacliError, "outcome unknown"):
                await client.WacliClient(Path("/bin/wacli"), Path("/store")).send("123@g.us", "test")
        self.assertTrue(process.killed)
        self.assertEqual(start.await_count, 1)


class Response(io.BytesIO):
    def geturl(self):
        return "https://github.com/example/release"

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class InstallerTests(unittest.TestCase):
    def test_paths_follow_home_assistant_config_directory(self):
        with tempfile.TemporaryDirectory() as config:
            binary, store = installer.paths(config)
            self.assertEqual(binary, Path(config) / "wacli/bin/wacli")
            self.assertEqual(store, Path(config) / "wacli/store")

    def test_verified_install_and_offline_restart(self):
        for architecture in ("x86_64", "aarch64"):
            with self.subTest(architecture=architecture), tempfile.TemporaryDirectory() as config:
                payload = b"fake static binary"
                metadata = {
                    "url": "https://github.com/example/release",
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                with patch.object(installer.platform, "system", return_value="Linux"), patch.object(
                    installer.platform, "machine", return_value=architecture
                ), patch.object(installer, "_metadata", return_value=metadata), patch.object(
                    installer, "urlopen", side_effect=lambda *_args, **_kwargs: Response(payload)
                ) as download:
                    binary = installer.ensure_binary(config)
                    self.assertEqual(installer.installed_binary(config), binary)
                self.assertEqual(download.call_count, 1)
                self.assertEqual(binary.read_bytes(), payload)
                self.assertEqual(binary.stat().st_mode & 0o777, 0o700)

    def test_architecture_selects_matching_metadata(self):
        version = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["version"]
        for architecture, filename in (("x86_64", "binary.json"), ("aarch64", "binary-arm64.json")):
            with self.subTest(architecture=architecture), patch.object(
                installer.platform, "machine", return_value=architecture
            ):
                self.assertEqual(installer._metadata()["version"], version)
                self.assertTrue(installer._metadata()["url"].endswith(
                    "/wacli-linux-arm64" if filename == "binary-arm64.json" else "/wacli-linux-amd64"
                ))
        with patch.object(installer.platform, "system", return_value="Linux"), patch.object(
            installer.platform, "machine", return_value="riscv64"
        ), self.assertRaisesRegex(installer.InstallError, "Unsupported Linux architecture"):
            installer._verified_metadata()

    def test_checksum_mismatch_does_not_replace_binary_or_store(self):
        with tempfile.TemporaryDirectory() as config:
            binary, store = installer.paths(config)
            store.mkdir(parents=True, mode=0o700)
            marker = store / "session.db"
            marker.write_bytes(b"session")
            metadata = {"url": "https://github.com/example/release", "sha256": "0" * 64}
            with patch.object(installer.platform, "system", return_value="Linux"), patch.object(
                installer.platform, "machine", return_value="x86_64"
            ), patch.object(installer, "_metadata", return_value=metadata), patch.object(
                installer, "urlopen", side_effect=lambda *_args, **_kwargs: Response(b"wrong")
            ):
                with self.assertRaises(installer.InstallError):
                    installer.ensure_binary(config)
            self.assertFalse(binary.exists())
            self.assertEqual(marker.read_bytes(), b"session")


class InboundCoreTests(unittest.TestCase):
    def test_secret_is_private_persistent_and_signed(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "store"
            store.mkdir(mode=0o700)
            path, secret = inbound_core.webhook_secret(store)
            self.assertEqual(inbound_core.webhook_secret(store), (path, secret))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            body = b'{"Text":"hello"}'
            signature = "sha256=" + __import__("hmac").new(secret, body, hashlib.sha256).hexdigest()
            self.assertTrue(inbound_core.valid_signature(secret, body, signature))
            self.assertFalse(inbound_core.valid_signature(secret, body + b" ", signature))
            self.assertTrue(inbound_core.is_loopback("127.0.0.1"))
            self.assertFalse(inbound_core.is_loopback("192.168.1.1"))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                inbound_core.webhook_secret(store)

    def test_message_filter_and_approved_command(self):
        from datetime import datetime, timezone, timedelta

        now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        payload = {
            "Chat": "123@g.us", "SenderJID": "12345678@s.whatsapp.net", "ID": "abc",
            "Timestamp": now.isoformat(), "FromMe": False, "Text": "/status",
        }
        def parse(**changes):
            return inbound_core.normalize_message(
                json.dumps({**payload, **changes}).encode(), {"123@g.us"}, now
            )

        message = parse()
        self.assertEqual(message["text"], "/status")
        self.assertTrue(inbound_core.is_authorized_status(
            message, "123@g.us", "12345678@s.whatsapp.net"
        ))
        self.assertFalse(inbound_core.is_authorized_status(
            message, "123@g.us", "87654321@s.whatsapp.net"
        ))
        self.assertIsNone(parse(FromMe=True))
        self.assertEqual(
            inbound_core.normalize_message(
                json.dumps({**payload, "FromMe": True}).encode(), {"123@g.us"}, now,
                allow_self=True,
            )["text"], "/status",
        )
        self.assertIsNone(parse(Chat="999@g.us"))
        self.assertIsNone(parse(EventType="receipt"))
        self.assertIsNone(parse(Timestamp=(now - timedelta(minutes=11)).isoformat()))
        self.assertIsNone(parse(Timestamp=(now + timedelta(minutes=2)).isoformat()))
        self.assertEqual(inbound_core.message_key(message), inbound_core.message_key(parse()))
        for rejected in (
            "/boiler", "/wicket", "/gate", "/test", "/loop",
            "/status extra", "/unknown",
        ):
            message["text"] = rejected
            self.assertFalse(inbound_core.is_authorized_status(
                message, "123@g.us", "12345678@s.whatsapp.net"
            ))


class InboundBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_authorized_command_is_deduplicated_and_others_are_not_commands(self):
        homeassistant = types.ModuleType("homeassistant")
        components = types.ModuleType("homeassistant.components")
        http = types.ModuleType("homeassistant.components.http")
        http.HomeAssistantView = type("HomeAssistantView", (), {})
        helpers = types.ModuleType("homeassistant.helpers")
        storage = types.ModuleType("homeassistant.helpers.storage")
        entity_registry = types.ModuleType("homeassistant.helpers.entity_registry")
        entity_registry.async_get = MagicMock(return_value=object())
        entity_registry.async_entries_for_config_entry = MagicMock(
            side_effect=lambda _registry, entry_id: [types.SimpleNamespace(
                entity_id={
                    "group-entry": "notify.whatsapp_home",
                    "person-entry": "notify.whatsapp_person",
                }[entry_id]
            )]
        )
        helpers.entity_registry = entity_registry

        class Store:
            def __init__(self, *_args):
                self.saved = None

            async def async_load(self):
                return None

            def async_delay_save(self, callback, _delay):
                self.saved = callback()

            async def async_save(self, data):
                self.saved = data

        storage.Store = Store
        aiohttp = types.ModuleType("aiohttp")
        web = types.ModuleType("aiohttp.web")
        web.Request = type("Request", (), {})
        web.Response = type("Response", (), {})
        aiohttp.web = web
        modules = {
            "homeassistant": homeassistant,
            "homeassistant.components": components,
            "homeassistant.components.http": http,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.entity_registry": entity_registry,
            "homeassistant.helpers.storage": storage,
            "aiohttp": aiohttp,
            "aiohttp.web": web,
        }
        with patch.dict(sys.modules, modules):
            inbound = load("inbound")
        tasks = []
        def schedule(coro, _name):
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task

        async def drain():
            await asyncio.gather(*tasks)
            tasks.clear()

        hass = types.SimpleNamespace(
            bus=types.SimpleNamespace(async_fire=MagicMock()),
            async_create_background_task=schedule,
        )
        bridge = inbound.InboundBridge(hass, "2026.12.25", "hass-whatsup-wacli-notifier")
        bridge._client = types.SimpleNamespace(send=AsyncMock(return_value="accepted"))
        entry = types.SimpleNamespace(
            entry_id="group-entry",
            data={
                "target_jid": "123@g.us", "target_type": "group",
                "target_name": "Home Automation Alerts",
            },
            options={"command_sender_jid": "12345678@s.whatsapp.net"},
        )
        bridge._entries[entry.entry_id] = entry
        bridge._entries["person-entry"] = types.SimpleNamespace(
            entry_id="person-entry",
            data={
                "target_jid": "87654321@s.whatsapp.net", "target_type": "contact",
                "target_name": "Alex",
            },
            options={},
        )
        from datetime import datetime, timezone

        payload = {
            "Chat": "123@g.us", "SenderJID": "12345678@s.whatsapp.net",
            "ID": "msg-1", "Timestamp": datetime.now(timezone.utc).isoformat(),
            "FromMe": False, "Text": "/status",
        }
        await bridge.async_receive(json.dumps(payload).encode())
        self.assertEqual(
            [call.args[0] for call in hass.bus.async_fire.call_args_list],
            ["wacli_notify_message"],
        )
        await drain()
        recipient, reply = bridge._client.send.call_args.args
        self.assertEqual(recipient, "123@g.us")
        self.assertIn("Integration: hass-whatsup-wacli-notifier", reply)
        self.assertIn("Version: 2026.12.25", reply)
        self.assertIn("Destinations (2):", reply)
        self.assertIn("Group: Home Automation Alerts -> notify.whatsapp_home", reply)
        self.assertIn("Person: Alex -> notify.whatsapp_person", reply)
        self.assertNotIn("87654321@s.whatsapp.net", reply)
        await bridge.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 1)
        self.assertEqual(bridge._client.send.call_count, 1)
        payload.update(ID="msg-2", SenderJID="87654321@s.whatsapp.net")
        await bridge.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 2)
        self.assertEqual(bridge._client.send.call_count, 1)
        self.assertEqual(len(bridge._seen_store.saved["keys"]), 1)
        after_restart = inbound.InboundBridge(hass)
        after_restart._entries[entry.entry_id] = entry
        after_restart._command_seen.extend(bridge._seen_store.saved["keys"])
        after_restart._command_seen_set = set(after_restart._command_seen)
        payload.update(ID="msg-1", SenderJID="12345678@s.whatsapp.net")
        await after_restart.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 2)
        entry.options = {"command_access": "group_members"}
        after_restart._client = types.SimpleNamespace(
            group_members=AsyncMock(return_value={"87654321@s.whatsapp.net"}),
            send=AsyncMock(return_value="accepted"),
        )
        payload.update(ID="msg-3", SenderJID="87654321@s.whatsapp.net")
        await after_restart.async_receive(json.dumps(payload).encode())
        await drain()
        self.assertEqual(hass.bus.async_fire.call_count, 3)
        self.assertEqual(after_restart._client.send.call_count, 1)
        payload.update(ID="msg-4")
        after_restart._client.group_members.return_value = set()
        await after_restart.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 4)
        self.assertEqual(hass.bus.async_fire.call_args.args[0], "wacli_notify_message")
        payload.update(ID="msg-5")
        after_restart._client.group_members.side_effect = client.WacliError("network unavailable")
        await after_restart.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 5)
        self.assertEqual(hass.bus.async_fire.call_args.args[0], "wacli_notify_message")
        entry.data = {"target_jid": "87654321@s.whatsapp.net", "target_type": "contact"}
        after_restart._client.group_members.side_effect = None
        after_restart._client.group_members.return_value = {"87654321@s.whatsapp.net"}
        payload.update(ID="msg-6", Chat="87654321@s.whatsapp.net")
        await after_restart.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 6)
        self.assertEqual(hass.bus.async_fire.call_args.args[0], "wacli_notify_message")
        entry.data = {"target_jid": "123@g.us", "target_type": "group"}
        entry.options = {"command_access": "disabled"}
        payload.update(ID="msg-7", Chat="123@g.us")
        await after_restart.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 7)
        self.assertEqual(hass.bus.async_fire.call_args.args[0], "wacli_notify_message")
        entry.options = {"command_access": "group_members"}
        payload.update(ID="msg-8", FromMe=True)
        await after_restart.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 7)
        after_restart._client.group_members = AsyncMock(
            return_value={"87654321@s.whatsapp.net"}
        )
        record = {
            "ChatJID": "123@g.us", "MsgID": "msg-8",
            "SenderJID": "87654321@s.whatsapp.net",
            "Timestamp": payload["Timestamp"], "FromMe": True, "Text": "/status",
        }
        async def read_once(_chats, _checkpoint):
            after_restart._wait_chats = ()
            return {"next_checkpoint": "next", "local_send": True, "message": record}

        after_restart._wait_chats = ("123@g.us",)
        after_restart._client.wait_message = read_once
        await after_restart._read_same_account_messages(("123@g.us",))
        self.assertEqual(hass.bus.async_fire.call_count, 7)

        async def read_phone(_chats, _checkpoint):
            after_restart._wait_chats = ()
            return {"next_checkpoint": "next", "local_send": False, "message": record}

        after_restart._wait_chats = ("123@g.us",)
        after_restart._client.wait_message = read_phone
        await after_restart._read_same_account_messages(("123@g.us",))
        await drain()
        self.assertEqual(hass.bus.async_fire.call_count, 8)
        self.assertEqual(after_restart._client.send.call_count, 2)

        payload.update(ID="msg-9", FromMe=False, Text="/gate")
        await after_restart.async_receive(json.dumps(payload).encode())
        self.assertEqual(hass.bus.async_fire.call_count, 9)
        self.assertEqual(hass.bus.async_fire.call_args.args[0], "wacli_notify_message")
        self.assertEqual(after_restart._client.send.call_count, 2)


class MediaTests(unittest.TestCase):
    def test_allowed_host_is_exact_and_private_only_for_ip_literals(self):
        self.assertEqual(media.validate_allowed_host(" Camera.LAN "), "camera.lan")
        self.assertEqual(media.validate_allowed_host("192.168.50.10"), "192.168.50.10")
        for host in ("*.lan", "camera.lan:5005", "http://camera.lan", "127.0.0.1", "localhost", "::1", "1.1.1.1"):
            with self.subTest(host=host), self.assertRaises(media.MediaError):
                media.validate_allowed_host(host)

    def test_url_requires_public_https_or_exact_allowed_lan_host(self):
        def resolve(host, port, **_kwargs):
            address = "192.168.50.10" if host == "camera.lan" else "93.184.216.34"
            return [(None, None, None, None, (address, port))]

        with patch.object(media.socket, "getaddrinfo", side_effect=resolve):
            target = media._url_target("http://camera.lan:5005/photo.jpg", ["camera.lan"])
            self.assertEqual(target[3], "192.168.50.10")
            self.assertEqual(target[-1], "photo.jpg")
            for url, hosts in (
                ("http://camera.lan/photo.jpg", []),
                ("https://camera.lan/photo.jpg", []),
                ("http://user:secret@camera.lan/photo.jpg", ["camera.lan"]),
                ("http://camera.lan/photo.jpg#fragment", ["camera.lan"]),
                ("http://example.com/photo.jpg", []),
                ("http://[broken/photo.jpg", []),
            ):
                with self.subTest(url=url), self.assertRaises(media.MediaError):
                    media._url_target(url, hosts)
            self.assertEqual(media._url_target("https://example.com/photo.jpg", [])[3], "93.184.216.34")

    def test_url_rejects_loopback_even_when_allowlisted(self):
        with patch.object(media.socket, "getaddrinfo", return_value=[
            (None, None, None, None, ("127.0.0.1", 80))
        ]):
            with self.assertRaises(media.MediaError):
                media._url_target("http://camera.lan/photo", ["camera.lan"])

    def test_download_rejects_redirects_and_oversized_responses(self):
        class Connection:
            status = 302
            length = None

            def request(self, *_args, **_kwargs):
                pass

            def getresponse(self):
                return self

            def getheader(self, _name):
                return self.length

            def close(self):
                pass

        connection = Connection()
        with tempfile.TemporaryDirectory() as folder, patch.object(
            media.socket, "getaddrinfo", return_value=[
                (None, None, None, None, ("192.168.50.10", 80))
            ]
        ), patch.object(media, "_PinnedHTTPConnection", return_value=connection):
            target = Path(folder) / "download"
            with self.assertRaises(media.MediaError):
                media.download_url("http://camera.lan/photo.jpg", ["camera.lan"], target)
            self.assertFalse(target.exists())
            connection.status = 200
            connection.length = str(media.MAX_MEDIA_BYTES + 1)
            with self.assertRaises(media.MediaError):
                media.download_url("http://camera.lan/photo.jpg", ["camera.lan"], target)
            self.assertFalse(target.exists())

    def test_image_bytes_keep_an_extension(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "image"
            self.assertEqual(media.write_bytes(b"jpeg", "image/jpeg", target), "media.jpg")

    def test_special_file_cannot_block_staging(self):
        with tempfile.TemporaryDirectory() as folder:
            pipe = Path(folder) / "pipe"
            os.mkfifo(pipe)
            with self.assertRaises(media.MediaError):
                media.copy_file(pipe, Path(folder) / "copy")

    def test_local_staging_is_private_bounded_and_cleaned(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder)
            source = config / "photo.jpg"
            source.write_bytes(b"jpeg")

            class Hass:
                class Config:
                    config_dir = folder

                    def is_allowed_path(self, path):
                        return path == str(source.resolve())

                config = Config()

                async def async_add_executor_job(self, func, *args):
                    return func(*args)

            async def run():
                async with media.staged_media(Hass(), str(source), []) as (path, name):
                    self.assertEqual(path.read_bytes(), b"jpeg")
                    self.assertEqual(path.suffix, ".jpg")
                    self.assertEqual(name, "photo.jpg")
                    self.assertEqual(path.parent.stat().st_mode & 0o077, 0)
                self.assertFalse(path.exists())

            asyncio.run(run())
            with (config / "oversize.bin").open("wb") as output:
                output.truncate(media.MAX_MEDIA_BYTES + 1)
            with self.assertRaises(media.MediaError):
                media.copy_file(config / "oversize.bin", config / "copy.bin")


class TranslationTests(unittest.TestCase):
    def test_custom_integration_ships_english_config_flow_text(self):
        source = json.loads((ROOT / "strings.json").read_text(encoding="utf-8"))
        shipped = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(source, shipped)
        self.assertIn("{code}", shipped["config"]["step"]["confirm"]["description"])
        self.assertEqual(
            set(shipped["config"]["step"]["destination"]["menu_options"]),
            {"group", "contact"},
        )
        options = shipped["options"]["step"]["init"]
        self.assertIn("Allowed hostlist:", options["description"])
        self.assertEqual(set(options["data_description"]), {"command_access"})
        self.assertNotEqual(options["data"]["command_access"], "command_access")


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_group_keeps_its_entity_unique_id(self):
        homeassistant = types.ModuleType("homeassistant")
        ha_config_entries = types.ModuleType("homeassistant.config_entries")
        ha_config_entries.ConfigEntry = type("ConfigEntry", (), {})
        ha_const = types.ModuleType("homeassistant.const")
        ha_const.Platform = types.SimpleNamespace(NOTIFY="notify")
        ha_core = types.ModuleType("homeassistant.core")
        ha_core.HomeAssistant = type("HomeAssistant", (), {})
        ha_exceptions = types.ModuleType("homeassistant.exceptions")
        ha_exceptions.ConfigEntryAuthFailed = type("ConfigEntryAuthFailed", (Exception,), {})
        ha_exceptions.ConfigEntryNotReady = type("ConfigEntryNotReady", (Exception,), {})
        ha_helpers = types.ModuleType("homeassistant.helpers")
        ha_config_validation = types.ModuleType("homeassistant.helpers.config_validation")
        ha_config_validation.config_entry_only_config_schema = lambda domain: ("config_entry_only", domain)
        ha_helpers.config_validation = ha_config_validation
        ha_loader = types.ModuleType("homeassistant.loader")
        ha_loader.async_get_integration = AsyncMock()
        services = types.ModuleType("wacli_notify.services")
        services.register_media_action = MagicMock()
        inbound = types.ModuleType("wacli_notify.inbound")
        inbound.InboundBridge = MagicMock()
        inbound.WacliInboundView = MagicMock()
        modules = {
            "homeassistant": homeassistant,
            "homeassistant.config_entries": ha_config_entries,
            "homeassistant.const": ha_const,
            "homeassistant.core": ha_core,
            "homeassistant.exceptions": ha_exceptions,
            "homeassistant.helpers": ha_helpers,
            "homeassistant.helpers.config_validation": ha_config_validation,
            "homeassistant.loader": ha_loader,
            "wacli_notify.services": services,
            "wacli_notify.inbound": inbound,
        }
        spec = importlib.util.spec_from_file_location(
            "wacli_notify", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
        )
        integration = importlib.util.module_from_spec(spec)
        modules["wacli_notify"] = integration
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(integration)
        self.assertEqual(integration.CONFIG_SCHEMA, ("config_entry_only", "wacli_notify"))

        entry = types.SimpleNamespace(
            version=1, entry_id="existing-id",
            data={"group_jid": "123@g.us", "group_name": "Home", "sender_hash": "hash"},
        )
        hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_update_entry=MagicMock()))
        self.assertTrue(await integration.async_migrate_entry(hass, entry))
        update = hass.config_entries.async_update_entry.call_args
        self.assertEqual(update.kwargs["unique_id"], "group:123@g.us")
        self.assertEqual(update.kwargs["data"]["target_jid"], "123@g.us")
        self.assertEqual(
            f"{entry.entry_id}_{update.kwargs['data']['target_jid']}",
            f"{entry.entry_id}_{entry.data['group_jid']}",
        )
        entry.data.pop("sender_hash")
        self.assertFalse(await integration.async_migrate_entry(hass, entry))


if __name__ == "__main__":
    unittest.main()
