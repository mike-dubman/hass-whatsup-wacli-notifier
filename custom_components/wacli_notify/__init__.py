"""Home Assistant integration for WhatsApp notifications."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.loader import async_get_integration

from .client import WacliClient, WacliError
from .const import (
    CONF_GROUP_JID, CONF_GROUP_NAME, CONF_SENDER_HASH, CONF_TARGET_JID,
    CONF_TARGET_NAME, CONF_TARGET_TYPE, DOMAIN, TARGET_GROUP,
)
from .inbound import InboundBridge, WacliInboundView
from .installer import InstallError, installed_binary, paths
from .services import register_media_action

PLATFORMS = [Platform.NOTIFY]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply an approved command sender change without restarting HA."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register shared actions and the signed local callback once."""
    register_media_action(hass)
    integration = await async_get_integration(hass, DOMAIN)
    bridge = InboundBridge(hass, integration.version or "unknown", integration.name)
    hass.data.setdefault(DOMAIN, {})["inbound"] = bridge
    hass.http.register_view(WacliInboundView(bridge))
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Keep the existing group's entity ID and paired store while unlocking new entries."""
    if entry.version != 1:
        return entry.version == 2
    jid = entry.data.get(CONF_GROUP_JID)
    if not isinstance(jid, str) or not isinstance(entry.data.get(CONF_SENDER_HASH), str):
        return False
    hass.config_entries.async_update_entry(
        entry,
        data={CONF_TARGET_TYPE: TARGET_GROUP, CONF_TARGET_JID: jid,
              CONF_TARGET_NAME: entry.data.get(CONF_GROUP_NAME, jid),
              CONF_SENDER_HASH: entry.data[CONF_SENDER_HASH]},
        unique_id=f"{TARGET_GROUP}:{jid}",
        version=2,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the sender without modifying the paired session."""
    try:
        binary = await hass.async_add_executor_job(installed_binary, hass.config.config_dir)
    except InstallError as exc:
        raise ConfigEntryNotReady(str(exc)) from exc
    except OSError as exc:
        raise ConfigEntryNotReady("wacli binary or private store is unavailable") from exc
    _binary, store = paths(hass.config.config_dir)
    runtime = hass.data.setdefault(DOMAIN, {})
    client = runtime.get("client")
    if client is None:
        client = WacliClient(binary, store)
        runtime["client"] = client
    try:
        if not await client.authenticated():
            raise ConfigEntryAuthFailed("WhatsApp pairing is required")
    except WacliError as exc:
        raise ConfigEntryNotReady("Could not check wacli pairing") from exc
    entry.runtime_data = client
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await runtime["inbound"].async_add_entry(entry, client)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload one notify entity without removing the shared sender session."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await hass.data[DOMAIN]["inbound"].async_remove_entry(entry.entry_id)
    return unloaded
