"""An installed update that is not running yet raises a repair asking for a restart."""
from datetime import timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.fortify_assist import version
from custom_components.fortify_assist.const import CONF_AGENT_NAME, DOMAIN

MODEL = "sensor.assistant_language_model"


@pytest.fixture(autouse=True)
async def base(hass: HomeAssistant):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})


async def setup_entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Assistant", options={CONF_AGENT_NAME: "Assistant"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def issue(hass):
    return ir.async_get(hass).async_get_issue(DOMAIN, version.ISSUE)


async def later(hass):
    async_fire_time_changed(hass, dt_util.utcnow() + version.CHECK_EVERY + timedelta(seconds=1))
    await hass.async_block_till_done()


async def test_the_loaded_version_is_on_the_language_model_sensor(hass):
    await setup_entry(hass)
    running = version.read_version()
    assert running and hass.states.get(MODEL).attributes["loaded_version"] == running
    assert issue(hass) is None


async def test_a_newer_version_on_disk_asks_for_a_restart(hass):
    entry = await setup_entry(hass)
    running = version.read_version()
    with patch.object(version, "read_version", return_value="99.0.0"):
        await later(hass)
        found = issue(hass)
        assert found is not None and found.severity is ir.IssueSeverity.WARNING
        assert found.translation_placeholders == {"version": "99.0.0", "loaded": running}
        assert await hass.config_entries.async_reload(entry.entry_id)  # a reload does not load the new files
        await hass.async_block_till_done()
        assert hass.states.get(MODEL).attributes["loaded_version"] == running and issue(hass) is not None
    await version.async_check(hass)  # the files match what is running again (the timer path is tested above)
    await hass.async_block_till_done()
    assert issue(hass) is None


def test_versions_compare_as_versions():
    assert version.newer("0.1.10", "0.1.9") and not version.newer("0.1.9", "0.1.9")
    assert not version.newer("0.1.8", "0.1.9") and not version.newer(None, "0.1.9") and not version.newer("x", None)
