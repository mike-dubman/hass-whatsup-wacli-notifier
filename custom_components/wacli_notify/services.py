"""WhatsApp-specific media action; standard notify.send_message remains text-only."""

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er

from .client import WacliAuthError, WacliError
from .const import CONF_ALLOWED_MEDIA_HOSTS, CONF_TARGET_JID, DOMAIN
from .media import MediaError, safe_filename, staged_media

SEND_MEDIA = "send_media"
SERVICE_SCHEMA = vol.Schema({
    vol.Required("entity_id"): cv.entity_id,
    vol.Required("source"): cv.string,
    vol.Optional("caption", default=""): cv.string,
    vol.Optional("mode", default="auto"): vol.In(("auto", "image", "video", "audio", "document")),
    vol.Optional("filename"): cv.string,
})


async def async_send_media(hass, call) -> None:
    """Resolve one configured notify entity and send one staged file."""
    entity = er.async_get(hass).async_get(call.data["entity_id"])
    if (entity is None or entity.domain != "notify" or entity.platform != DOMAIN
            or entity.config_entry_id is None):
        raise HomeAssistantError("Select a WhatsApp notify entity")
    entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise HomeAssistantError("WhatsApp destination is not loaded")
    filename = call.data.get("filename")
    if filename is not None:
        try:
            safe_filename(filename)
        except MediaError as exc:
            raise HomeAssistantError(str(exc)) from exc
    try:
        async with staged_media(
            hass, call.data["source"], entry.options.get(CONF_ALLOWED_MEDIA_HOSTS, [])
        ) as (path, source_name):
            await entry.runtime_data.send_file(
                entry.data[CONF_TARGET_JID], path, call.data["caption"],
                call.data["mode"], filename or source_name,
            )
    except WacliAuthError as exc:
        entry.async_start_reauth_if_available(hass)
        raise HomeAssistantError(str(exc)) from exc
    except (MediaError, WacliError, ValueError, OSError) as exc:
        raise HomeAssistantError(str(exc)) from exc


def register_media_action(hass) -> None:
    """Register once for all destinations; entity_id fixes the send target."""
    async def handle(call) -> None:
        await async_send_media(hass, call)

    hass.services.async_register(DOMAIN, SEND_MEDIA, handle, schema=SERVICE_SCHEMA)
