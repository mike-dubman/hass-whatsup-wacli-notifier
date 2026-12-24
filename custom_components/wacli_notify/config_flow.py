"""Pair a WhatsApp sender and choose one joined group."""

import asyncio
import hashlib
import json
import re
import signal

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult

from .client import WacliClient, WacliError
from .const import CONF_GROUP_JID, CONF_GROUP_NAME, CONF_SENDER_HASH, DOMAIN
from .installer import InstallError, ensure_binary, paths

PHONE = "phone"
GROUP = "group"
PHONE_PATTERN = re.compile(r"^[1-9][0-9]{7,14}$")


class WacliNotifyConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Onboard one paired sender and one group."""

    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._client: WacliClient | None = None
        self._pair: asyncio.subprocess.Process | None = None
        self._groups: dict[str, str] = {}
        self._pair_code: str | None = None
        self._sender_hash: str | None = None

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Install the verified binary and request a phone pairing code."""
        if self.source != config_entries.SOURCE_REAUTH:
            await self.async_set_unique_id("paired_sender")
            self._abort_if_unique_id_configured()
        errors: dict[str, str] = {}
        if user_input is not None:
            phone = re.sub(r"[ +()-]", "", user_input[PHONE])
            if not PHONE_PATTERN.fullmatch(phone):
                errors[PHONE] = "invalid_phone"
            else:
                self._sender_hash = hashlib.sha256(phone.encode()).hexdigest()
                if (self.source == config_entries.SOURCE_REAUTH and
                    self._sender_hash != self._get_reauth_entry().data[CONF_SENDER_HASH]):
                    errors[PHONE] = "wrong_sender"
                    return self.async_show_form(
                        step_id="user", data_schema=vol.Schema({vol.Required(PHONE): str}),
                        errors=errors,
                    )
                try:
                    binary = await self.hass.async_add_executor_job(
                        ensure_binary, self.hass.config.config_dir
                    )
                    _binary, store = paths(self.hass.config.config_dir)
                    self._client = WacliClient(binary, store)
                    status = await self._client.auth_status()
                    if status.get("authenticated") is True:
                        if status.get("phone") != phone:
                            errors[PHONE] = "wrong_sender"
                            return self.async_show_form(
                                step_id="user", data_schema=vol.Schema({vol.Required(PHONE): str}),
                                errors=errors,
                            )
                        if self.source == config_entries.SOURCE_REAUTH:
                            return self.async_update_reload_and_abort(self._get_reauth_entry())
                        return await self.async_step_group()
                    if self.source == config_entries.SOURCE_REAUTH:
                        try:
                            await self._client.run("auth", "logout", timeout=15)
                        except WacliError:
                            pass
                    self._pair = await asyncio.create_subprocess_exec(
                        str(binary), "--store", str(store), "--events", "auth",
                        "--phone", phone, "--idle-exit", "5s",
                        "--history-days", "1", "--history-max-per-chat", "1",
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.PIPE,
                        umask=0o077,
                    )
                    self._pair_code = await self._read_pair_code(self._pair)
                    asyncio.create_task(self._drain_and_reap(self._pair))
                    return await self.async_step_confirm()
                except (InstallError, WacliError, OSError, TimeoutError):
                    errors["base"] = "pairing_failed"
                    if self._pair is not None and self._pair.returncode is None:
                        self._pair.kill()
                        await self._pair.wait()
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema({vol.Required(PHONE): str}), errors=errors
        )

    async def _read_pair_code(self, process: asyncio.subprocess.Process) -> str:
        """Read only the machine event carrying the short-lived code."""
        assert process.stderr is not None
        async with asyncio.timeout(30):
            while line := await process.stderr.readline():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                data = event.get("data") if isinstance(event, dict) else None
                code = data.get("code") if isinstance(data, dict) else None
                if isinstance(event, dict) and event.get("event") == "pair_code" and isinstance(code, str):
                    return code
        raise WacliError("No pairing code received")

    @staticmethod
    async def _drain_and_reap(process: asyncio.subprocess.Process) -> None:
        """Bound the process even when a user closes the HA setup dialog."""
        try:
            async with asyncio.timeout(180):
                assert process.stderr is not None
                while await process.stderr.readline():
                    pass
                await process.wait()
        except TimeoutError:
            pass
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()

    async def async_step_confirm(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Accept a persisted session without waiting for bootstrap sync to end."""
        errors: dict[str, str] = {}
        if user_input is not None:
            assert self._pair is not None and self._client is not None
            try:
                status = await self._client.auth_status()
                if status.get("authenticated") is True:
                    await self._stop_pairing()
                    if (hashlib.sha256(str(status.get("phone", "")).encode()).hexdigest()
                        != self._sender_hash):
                        errors["base"] = "pairing_failed"
                    elif self.source == config_entries.SOURCE_REAUTH:
                        return self.async_update_reload_and_abort(self._get_reauth_entry())
                    else:
                        return await self.async_step_group()
                elif self._pair.returncode is not None:
                    errors["base"] = "pairing_failed"
                else:
                    errors["base"] = "pairing_pending"
            except WacliError:
                errors["base"] = "pairing_failed"
        return self.async_show_form(
            step_id="confirm", data_schema=vol.Schema({}), errors=errors,
            description_placeholders={"code": self._pair_code or ""},
        )

    async def _stop_pairing(self) -> None:
        """Release the auth process's store lock after the session is saved."""
        assert self._pair is not None
        if self._pair.returncode is not None:
            return
        try:
            self._pair.send_signal(signal.SIGINT)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(self._pair.wait(), timeout=15)
        except TimeoutError:
            try:
                self._pair.kill()
            except ProcessLookupError:
                pass
            await self._pair.wait()

    async def async_step_group(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Select a group by stable JID, not its mutable display name."""
        assert self._client is not None
        errors: dict[str, str] = {}
        if not self._groups:
            try:
                self._groups = {
                    item["jid"]: item["name"] for item in await self._client.groups()
                }
            except WacliError:
                errors["base"] = "group_refresh_failed"
        if user_input is not None and user_input.get(GROUP) in self._groups:
            jid = user_input[GROUP]
            return self.async_create_entry(
                title=f"WhatsApp: {self._groups[jid]}",
                data={CONF_GROUP_JID: jid, CONF_GROUP_NAME: self._groups[jid],
                      CONF_SENDER_HASH: self._sender_hash},
            )
        if not self._groups:
            errors["base"] = errors.get("base", "no_groups")
            return self.async_show_form(
                step_id="group", data_schema=vol.Schema({}), errors=errors
            )
        return self.async_show_form(
            step_id="group",
            data_schema=vol.Schema({vol.Required(GROUP): vol.In(self._groups)}),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict) -> ConfigFlowResult:
        """Pair the existing sender without changing its destination."""
        return await self.async_step_user()
