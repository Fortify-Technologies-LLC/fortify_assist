"""Fortify Assist: a high-accuracy conversation agent for Home Assistant."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .core.responses import preload
from .runtime import Runtime
from .sentence_triggers import async_register_services, async_start_trigger_check, async_stop_trigger_check

PLATFORMS = [Platform.CONVERSATION, Platform.SENSOR]

type FortifyConfigEntry = ConfigEntry[Runtime]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_register_services(hass)  # fortify_assist.handle: sentence triggers hand requests over
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FortifyConfigEntry) -> bool:
    await hass.async_add_executor_job(preload)  # read personality files off the event loop
    entry.runtime_data = Runtime.create(hass, entry)
    await entry.runtime_data.load_recent()  # what was heard and decided before the restart, for diagnostics
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    async_start_trigger_check(hass)  # sentence triggers that would answer "Done" for nothing
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FortifyConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.stop()
        if not [e for e in hass.config_entries.async_loaded_entries(DOMAIN) if e.entry_id != entry.entry_id]:
            async_stop_trigger_check(hass)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Removing the integration also removes what it remembered hearing."""
    from homeassistant.helpers.storage import Store

    await Store(hass, 1, f"fortify_assist.{entry.entry_id}.recent").async_remove()


async def _options_updated(hass: HomeAssistant, entry: FortifyConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
