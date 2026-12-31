"""Scripts started by voice, in a real Home Assistant core: a report a script hands back is what gets said."""
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.fortify_assist import ha_io
from custom_components.fortify_assist.const import CONF_AGENT_NAME, DOMAIN

AGENT = "conversation.assistant"
SCRIPTS = {
    "house_check": {"alias": "House Check", "sequence": [
        {"variables": {"answer": {"speech": "All doors are locked. Everything is closed.", "ok": True}}},
        {"stop": "done", "response_variable": "answer"}]},
    "door_report": {"alias": "Door Report", "sequence": [
        {"variables": {"answer": {"text": "The back door is open.", "ok": False}}},
        {"stop": "done", "response_variable": "answer"}]},
    "porch_on": {"alias": "Porch On", "sequence": [{"event": "porch_on_ran"}]},
    "slow_lab": {"alias": "Slow Lab", "sequence": [{"delay": {"seconds": 30}}, {"event": "slow_lab_done"}]},
}


@pytest.fixture(autouse=True)
async def base(hass: HomeAssistant):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    assert await async_setup_component(hass, "script", {"script": SCRIPTS})
    for key in SCRIPTS:
        async_expose_entity(hass, "conversation", f"script.{key}", True)


async def setup_entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Assistant", options={CONF_AGENT_NAME: "Assistant"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def say(hass, text):
    result = await conversation.async_converse(hass, text, None, Context(), language="en", agent_id=AGENT)
    return result.response.speech["plain"]["speech"]


async def test_a_report_the_script_returns_is_said(hass):
    await setup_entry(hass)
    assert await say(hass, "house check") == "All doors are locked. Everything is closed."
    assert await say(hass, "door report") == "The back door is open."


async def test_a_script_with_nothing_to_report_gets_the_usual_reply(hass):
    ran = []
    hass.bus.async_listen("porch_on_ran", lambda event: ran.append(event))
    await setup_entry(hass)
    said = await say(hass, "porch on")
    await hass.async_block_till_done()
    assert ran and "Porch On" in said


async def test_a_slow_script_keeps_running_and_the_reply_does_not_wait(hass):
    await setup_entry(hass)
    with patch.object(ha_io, "SCRIPT_WAIT", 0.05):
        said = await say(hass, "slow lab")
    assert "Slow Lab" in said
    assert hass.states.get("script.slow_lab").state == "on"  # still running in the background
    await hass.services.async_call("script", "turn_off", {"entity_id": "script.slow_lab"}, blocking=True)


def test_spoken_reply_reads_the_usual_keys():
    assert ha_io.spoken_reply({"speech": " Hi. "}) == "Hi."
    assert ha_io.spoken_reply({"ok": True, "text": "Closed."}) == "Closed."
    assert ha_io.spoken_reply({"ok": True}) is None and ha_io.spoken_reply(None) is None
    assert ha_io.spoken_reply({"speech": 3}) is None
