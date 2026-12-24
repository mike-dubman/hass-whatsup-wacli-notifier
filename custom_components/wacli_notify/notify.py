"""One notify entity for each approved WhatsApp destination."""

from typing import Any

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .client import WacliAuthError, WacliClient, WacliError
from .const import CONF_TARGET_JID, CONF_TARGET_NAME


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Create a stable entity for the configured recipient JID."""
    async_add_entities([WacliDestinationNotify(entry, entry.runtime_data)])


class WacliDestinationNotify(NotifyEntity):
    """Send plain text to one approved WhatsApp recipient."""

    _attr_has_entity_name = True
    _attr_supported_features = NotifyEntityFeature.TITLE

    def __init__(self, entry: ConfigEntry, client: WacliClient) -> None:
        self._entry = entry
        self._client = client
        self._attr_name = entry.data[CONF_TARGET_NAME]
        self._attr_unique_id = f"{entry.entry_id}_{entry.data[CONF_TARGET_JID]}"

    async def async_send_message(
        self, message: str, title: str | None = None, **kwargs: Any
    ) -> None:
        """Send text; reject unsupported media rather than dropping it."""
        if kwargs:
            raise HomeAssistantError("Use wacli_notify.send_media for media")
        if title:
            message = f"*{title}*\n{message}"
        try:
            await self._client.send(self._entry.data[CONF_TARGET_JID], message)
        except WacliAuthError as exc:
            self._attr_available = False
            self.async_write_ha_state()
            self._entry.async_start_reauth_if_available(self.hass)
            raise HomeAssistantError(str(exc)) from exc
        except (WacliError, ValueError) as exc:
            raise HomeAssistantError(str(exc)) from exc
