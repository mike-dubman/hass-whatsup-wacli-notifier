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


load("const")
client = load("client")
installer = load("installer")
media = load("media")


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
        with tempfile.TemporaryDirectory() as config:
            payload = b"fake static binary"
            metadata = {
                "url": "https://github.com/example/release",
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            with patch.object(installer.platform, "system", return_value="Linux"), patch.object(
                installer.platform, "machine", return_value="x86_64"
            ), patch.object(installer, "_metadata", return_value=metadata), patch.object(
                installer, "urlopen", side_effect=lambda *_args, **_kwargs: Response(payload)
            ) as download:
                binary = installer.ensure_binary(config)
                self.assertEqual(installer.installed_binary(config), binary)
            self.assertEqual(download.call_count, 1)
            self.assertEqual(binary.read_bytes(), payload)
            self.assertEqual(binary.stat().st_mode & 0o777, 0o700)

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
        services = types.ModuleType("wacli_notify.services")
        services.register_media_action = MagicMock()
        modules = {
            "homeassistant": homeassistant,
            "homeassistant.config_entries": ha_config_entries,
            "homeassistant.const": ha_const,
            "homeassistant.core": ha_core,
            "homeassistant.exceptions": ha_exceptions,
            "wacli_notify.services": services,
        }
        spec = importlib.util.spec_from_file_location(
            "wacli_notify", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
        )
        integration = importlib.util.module_from_spec(spec)
        modules["wacli_notify"] = integration
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(integration)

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
