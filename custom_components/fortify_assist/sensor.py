"""Diagnostic sensors: how the assistant is doing, for dashboards and wall panels.

Entity states are recorded in history, so nothing heard or said, no room, no action and no server address or key
ever goes into them.
"""
from __future__ import annotations

import re

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FortifyConfigEntry
from .const import SIGNAL_REQUEST
from .core.types import Kind
from .runtime import device_info
from .version import loaded_version

OUTCOMES = [kind.value for kind in Kind] + ["home_assistant", "error"]  # every decision a request can end in
NO_MODEL = "none"
# some servers name a model by where its file is, which can carry a user name
FILE_PATH = re.compile(r"^(?:[/\\~.]|[A-Za-z]:|\w+://)|\.gguf$", re.I)


def model_name(name: str) -> str:
    if FILE_PATH.search(name):
        name = re.split(r"[/\\]", name.rstrip("/\\"))[-1]
    return name[:255]  # the longest state Home Assistant accepts


async def async_setup_entry(hass: HomeAssistant, entry: FortifyConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([LanguageModelSensor(entry, loaded_version(hass)), LastOutcomeSensor(entry), LastReplyTimeSensor(entry)])


class FortifySensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: FortifyConfigEntry, key: str) -> None:
        self.entry = entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info(entry)


class LanguageModelSensor(FortifySensor):
    """The model asked first, and the one tried if it fails. Changing either reloads the integration."""

    def __init__(self, entry: FortifyConfigEntry, loaded: str | None = None) -> None:
        super().__init__(entry, "language_model")
        tiers = [client.name.partition(":") for client in entry.runtime_data.pipeline.llm_tiers]  # "provider:model"
        self._attr_native_value = model_name(tiers[0][2]) if tiers else NO_MODEL
        self._attr_extra_state_attributes = {
            "provider": tiers[0][0] if tiers else None,
            "fallback_provider": tiers[1][0] if len(tiers) > 1 else None,
            "fallback_model": model_name(tiers[1][2]) if len(tiers) > 1 else None,
            "loaded_version": loaded,  # the Fortify Assist version running until the next restart
        }


class LastRequestSensor(FortifySensor):
    """Follows the newest request record, including the one remembered from before a restart."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, SIGNAL_REQUEST.format(self.entry.entry_id), self._request_handled))
        self._read()

    @callback
    def _request_handled(self) -> None:
        self._read()
        self.async_write_ha_state()

    def _read(self) -> None:
        recent = self.entry.runtime_data.recent
        self._attr_native_value = self._value(recent[-1]) if recent else None

    def _value(self, record: dict):
        raise NotImplementedError


class LastOutcomeSensor(LastRequestSensor):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = OUTCOMES

    def __init__(self, entry: FortifyConfigEntry) -> None:
        super().__init__(entry, "last_outcome")

    def _value(self, record: dict) -> str | None:
        decision = record.get("decision")
        return decision if decision in OUTCOMES else None


class LastReplyTimeSensor(LastRequestSensor):
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, entry: FortifyConfigEntry) -> None:
        super().__init__(entry, "last_reply_time")

    def _value(self, record: dict) -> int | None:
        return record.get("milliseconds")
