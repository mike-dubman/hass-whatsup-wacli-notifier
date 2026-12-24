"""Home Assistant integration for send-only WhatsApp notifications."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .client import WacliClient, WacliError
from .installer import InstallError, installed_binary, paths

PLATFORMS = [Platform.NOTIFY]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the sender without modifying the paired session."""
    try:
        binary = await hass.async_add_executor_job(installed_binary, hass.config.config_dir)
    except InstallError as exc:
        raise ConfigEntryNotReady(str(exc)) from exc
    except OSError as exc:
        raise ConfigEntryNotReady("wacli binary or private store is unavailable") from exc
    _binary, store = paths(hass.config.config_dir)
    client = WacliClient(binary, store)
    try:
        if not await client.authenticated():
            raise ConfigEntryAuthFailed("WhatsApp pairing is required")
    except WacliError as exc:
        raise ConfigEntryNotReady("Could not check wacli pairing") from exc
    entry.runtime_data = client
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the notify entity; no persistent process exists in v1."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
