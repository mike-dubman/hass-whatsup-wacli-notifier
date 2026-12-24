"""Read the installed custom integration's pairing text through HA's loader."""

import asyncio
import sys

from homeassistant.core import HomeAssistant
from homeassistant.helpers.translation import async_get_translations
from homeassistant import loader


async def main() -> None:
    hass = HomeAssistant("/config")
    loader.async_setup(hass)
    translations = await async_get_translations(
        hass, sys.argv[1] if len(sys.argv) > 1 else "en", "config", {"wacli_notify"}, True
    )
    for key, value in translations.items():
        if key.startswith("component.wacli_notify.config.step.confirm"):
            print(f"{key}: {value}")
    await hass.async_stop()


if __name__ == "__main__":
    asyncio.run(main())
