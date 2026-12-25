"""Pair one WhatsApp sender and configure one destination per entry."""

import asyncio
import hashlib
import json
import re
import signal

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult

from .client import WacliClient, WacliError
from .const import (
    COMMAND_ACCESS_CONTACT, COMMAND_ACCESS_DISABLED, COMMAND_ACCESS_GROUP,
    CONF_ALLOWED_MEDIA_HOSTS, CONF_COMMAND_ACCESS, CONF_COMMAND_SENDER_JID,
    CONF_SENDER_HASH, CONF_TARGET_JID, CONF_TARGET_NAME, CONF_TARGET_TYPE,
    DOMAIN, TARGET_CONTACT, TARGET_GROUP, command_access_mode,
)
from .installer import InstallError, ensure_binary, installed_binary, paths
from .media import MediaError, validate_allowed_host

PHONE = "phone"
GROUP = "group"
CONTACT = "contact"
PHONE_PATTERN = re.compile(r"^[1-9][0-9]{7,14}$")


class WacliNotifyConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Onboard one approved destination using the shared paired sender."""

    VERSION = 2

    def _finish_reauth(self) -> ConfigFlowResult:
        """Reload every destination after their shared session is repaired."""
        entry = self._get_reauth_entry()
        for other in self.hass.config_entries.async_entries(DOMAIN):
            if other.entry_id != entry.entry_id:
                self.hass.config_entries.async_schedule_reload(other.entry_id)
        return self.async_update_reload_and_abort(entry)

    def __init__(self) -> None:
        super().__init__()
        self._client: WacliClient | None = None
        self._pair: asyncio.subprocess.Process | None = None
        self._groups: dict[str, str] = {}
        self._contacts: dict[str, str] = {}
        self._pair_code: str | None = None
        self._sender_hash: str | None = None
        self._paired_phone: str | None = None

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Install the verified binary and request a phone pairing code."""
        errors: dict[str, str] = {}
        if user_input is not None:
            phone = re.sub(r"[ +()-]", "", user_input[PHONE])
            if not PHONE_PATTERN.fullmatch(phone):
                errors[PHONE] = "invalid_phone"
            else:
                self._paired_phone = phone
                self._sender_hash = hashlib.sha256(phone.encode()).hexdigest()
                if (self.source != config_entries.SOURCE_REAUTH and any(
                    entry.data.get(CONF_SENDER_HASH) != self._sender_hash
                    for entry in self._async_current_entries()
                )):
                    errors[PHONE] = "wrong_sender"
                    return self.async_show_form(
                        step_id="user", data_schema=vol.Schema({vol.Required(PHONE): str}),
                        errors=errors,
                    )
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
                            return self._finish_reauth()
                        return await self.async_step_destination()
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
                        return self._finish_reauth()
                    else:
                        return await self.async_step_destination()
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

    async def async_step_destination(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Choose the type of fixed recipient."""
        return self.async_show_menu(step_id="destination", menu_options=[GROUP, CONTACT])

    async def _create_destination(self, kind: str, jid: str, name: str) -> ConfigFlowResult:
        await self.async_set_unique_id(f"{kind}:{jid}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"WhatsApp: {name}",
            data={CONF_TARGET_TYPE: kind, CONF_TARGET_JID: jid,
                  CONF_TARGET_NAME: name, CONF_SENDER_HASH: self._sender_hash},
        )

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
            return await self._create_destination(TARGET_GROUP, jid, self._groups[jid])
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

    async def async_step_contact(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Choose only a synced contact, never an arbitrary service target."""
        assert self._client is not None
        errors: dict[str, str] = {}
        if not self._contacts:
            try:
                self._contacts = {
                    item["jid"]: item["name"] for item in await self._client.contacts()
                }
            except WacliError:
                errors["base"] = "contact_refresh_failed"
        if user_input is not None and user_input.get(CONTACT) in self._contacts:
            jid = user_input[CONTACT]
            if jid == f"{self._paired_phone}@s.whatsapp.net":
                errors[CONTACT] = "own_contact"
            else:
                return await self._create_destination(TARGET_CONTACT, jid, self._contacts[jid])
        if not self._contacts:
            errors["base"] = errors.get("base", "no_contacts")
            return self.async_show_form(step_id="contact", data_schema=vol.Schema({}), errors=errors)
        return self.async_show_form(
            step_id="contact",
            data_schema=vol.Schema({vol.Required(CONTACT): vol.In(self._contacts)}),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict) -> ConfigFlowResult:
        """Pair the existing sender without changing its destination."""
        return await self.async_step_user()

    @staticmethod
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        return WacliNotifyOptionsFlow()


class WacliNotifyOptionsFlow(config_entries.OptionsFlow):
    """Set media hosts and one explicit command-access mode for a group."""

    def __init__(self) -> None:
        self._contact_choices: dict[str, str] | None = None
        self._pending_hosts: list[str] = []

    async def _command_contacts(self) -> dict[str, str]:
        if self._contact_choices is not None:
            return self._contact_choices
        choices: dict[str, str] = {}
        try:
            binary = await self.hass.async_add_executor_job(
                installed_binary, self.hass.config.config_dir
            )
            _binary, store = paths(self.hass.config.config_dir)
            client = WacliClient(binary, store)
            choices.update({item["jid"]: item["name"] for item in await client.synced_contacts()})
        except (InstallError, WacliError, OSError):
            pass
        current = self.config_entry.options.get(CONF_COMMAND_SENDER_JID, "")
        if current and current not in choices:
            choices[current] = current
        self._contact_choices = choices
        return choices

    async def async_step_init(self, user_input: dict | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            raw = user_input.get(CONF_ALLOWED_MEDIA_HOSTS, "")
            try:
                hosts = [
                    validate_allowed_host(host) for host in raw.split(",") if host.strip()
                ]
            except MediaError:
                errors[CONF_ALLOWED_MEDIA_HOSTS] = "invalid_media_host"
            mode = user_input.get(CONF_COMMAND_ACCESS, COMMAND_ACCESS_DISABLED)
            if mode != COMMAND_ACCESS_DISABLED and any(
                other.entry_id != self.config_entry.entry_id
                and command_access_mode(other.options) != COMMAND_ACCESS_DISABLED
                for other in self.hass.config_entries.async_entries(DOMAIN)
            ):
                errors[CONF_COMMAND_ACCESS] = "command_group_in_use"
            if not errors:
                options = {CONF_ALLOWED_MEDIA_HOSTS: sorted(set(hosts))}
                if self.config_entry.data.get(CONF_TARGET_TYPE) == TARGET_GROUP:
                    if mode == COMMAND_ACCESS_CONTACT:
                        self._pending_hosts = options[CONF_ALLOWED_MEDIA_HOSTS]
                        return await self.async_step_command_contact()
                    options[CONF_COMMAND_ACCESS] = mode
                    options[CONF_COMMAND_SENDER_JID] = ""
                return self.async_create_entry(title="", data=options)
        current = ", ".join(self.config_entry.options.get(CONF_ALLOWED_MEDIA_HOSTS, []))
        fields = {vol.Optional(CONF_ALLOWED_MEDIA_HOSTS, default=current): str}
        if self.config_entry.data.get(CONF_TARGET_TYPE) == TARGET_GROUP:
            fields[vol.Required(
                CONF_COMMAND_ACCESS,
                default=command_access_mode(self.config_entry.options),
            )] = vol.In({
                COMMAND_ACCESS_DISABLED: "Disabled",
                COMMAND_ACCESS_CONTACT: "One selected person in this group",
                COMMAND_ACCESS_GROUP: "All current members of this group (including gate commands)",
            })
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(fields),
            errors=errors,
        )

    async def async_step_command_contact(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Select the sole authorized member without allowing arbitrary JIDs."""
        choices = await self._command_contacts()
        if user_input is not None and user_input.get(CONF_COMMAND_SENDER_JID) in choices:
            return self.async_create_entry(title="", data={
                CONF_ALLOWED_MEDIA_HOSTS: self._pending_hosts,
                CONF_COMMAND_ACCESS: COMMAND_ACCESS_CONTACT,
                CONF_COMMAND_SENDER_JID: user_input[CONF_COMMAND_SENDER_JID],
            })
        if not choices:
            return self.async_show_form(
                step_id="command_contact", data_schema=vol.Schema({}),
                errors={"base": "no_contacts"},
            )
        current = self.config_entry.options.get(CONF_COMMAND_SENDER_JID, "")
        selected = vol.Required(CONF_COMMAND_SENDER_JID, default=current) if current else vol.Required(CONF_COMMAND_SENDER_JID)
        return self.async_show_form(
            step_id="command_contact",
            data_schema=vol.Schema({selected: vol.In(choices)}),
        )
