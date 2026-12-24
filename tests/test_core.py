"""Tests for the HA-independent sender and binary installer."""

import asyncio
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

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


class TranslationTests(unittest.TestCase):
    def test_custom_integration_ships_english_config_flow_text(self):
        source = json.loads((ROOT / "strings.json").read_text(encoding="utf-8"))
        shipped = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(source, shipped)
        self.assertIn("{code}", shipped["config"]["step"]["confirm"]["description"])


if __name__ == "__main__":
    unittest.main()
