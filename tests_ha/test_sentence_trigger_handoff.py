"""A sentence trigger that is not the right one for a request hands it to Fortify Assist instead of saying "Done"."""
from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.fortify_assist.const import DOMAIN
from test_integration import light_services, setup_entry

SPEAKER_AUTOMATION = {
    "id": "music_direct_play",
    "alias": "Music direct play",
    "triggers": [{"trigger": "conversation", "command": ["play {query} on [the] {room}", "turn on [the] {room}"]}],
    "actions": [
        {"if": [{"condition": "template", "value_template": "{{ trigger.slots.room != 'kitchen' }}"}],
         "then": [{"action": "fortify_assist.handle",
                   "data": {"text": "{{ trigger.sentence }}", "device_id": "{{ trigger.device_id }}"},
                   "response_variable": "handed"},
                  {"set_conversation_response": "{{ handed.speech }}"},
                  {"stop": "handed over"}]},
        {"set_conversation_response": "Playing in the kitchen"},
    ],
}


async def test_handle_returns_what_fortify_assist_said(hass: HomeAssistant):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    hass.states.async_set("light.desk", "off", {"friendly_name": "Desk Lamp"})
    async_expose_entity(hass, "conversation", "light.desk", True)
    calls = light_services(hass)
    await setup_entry(hass)
    response = await hass.services.async_call(DOMAIN, "handle", {"text": "turn on the desk lamp"},
                                              blocking=True, return_response=True)
    assert response["speech"]
    assert calls and calls[0][:2] == ("turn_on", "light.desk")


async def test_sentence_trigger_hands_off_instead_of_done(hass: HomeAssistant):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    hass.states.async_set("light.desk", "off", {"friendly_name": "Desk Lamp"})
    async_expose_entity(hass, "conversation", "light.desk", True)
    calls = light_services(hass)
    await setup_entry(hass)
    assert await async_setup_component(hass, "automation", {"automation": [SPEAKER_AUTOMATION]})
    await hass.async_block_till_done()
    # the built-in agent runs sentence triggers first, as the voice pipeline does
    result = await conversation.async_converse(hass, "turn on the desk lamp", None, Context(), language="en",
                                               agent_id=conversation.HOME_ASSISTANT_AGENT)
    assert result.response.speech["plain"]["speech"] != "Done"
    assert calls and calls[0][:2] == ("turn_on", "light.desk")


async def test_a_silent_stop_raises_a_repair(hass: HomeAssistant):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    silent = {"id": "silent", "alias": "Silent", "triggers": [{"trigger": "conversation", "command": "play {q} on {room}"}],
              "actions": [{"stop": "Room not recognised"}]}
    assert await async_setup_component(hass, "automation", {"automation": [silent, SPEAKER_AUTOMATION]})
    await setup_entry(hass)
    await hass.async_block_till_done()
    issues = {i for d, i in ir.async_get(hass).issues if d == DOMAIN}
    assert issues == {"silent_sentence_trigger_silent"}
