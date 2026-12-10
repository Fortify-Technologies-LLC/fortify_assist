"""The diagnostic sensors inside a real Home Assistant core. No model server is ever contacted."""
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components import conversation
from homeassistant.const import STATE_UNKNOWN, EntityCategory
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.fortify_assist.const import (CONF_AGENT_NAME, CONF_FALLBACK, CONF_MODEL, CONF_PRIMARY,
                                                    CONF_PROVIDER, CONF_URL, DOMAIN)
from custom_components.fortify_assist.core.llm import ScriptedLLM
from custom_components.fortify_assist.sensor import model_name

MODEL = "sensor.assistant_language_model"
OUTCOME = "sensor.assistant_last_request_outcome"
REPLY_TIME = "sensor.assistant_last_reply_time"


@pytest.fixture(autouse=True)
async def base(hass: HomeAssistant):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})


async def setup_entry(hass, **options) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Assistant", options={CONF_AGENT_NAME: "Assistant", **options})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def say(hass, text):
    await conversation.async_converse(hass, text, None, Context(), language="en", agent_id="conversation.assistant")
    await hass.async_block_till_done()


async def test_sensors_start_empty_and_share_the_agents_device(hass):
    entry = await setup_entry(hass)
    assert hass.states.get(MODEL).state == "none"
    assert hass.states.get(OUTCOME).state == STATE_UNKNOWN
    assert hass.states.get(REPLY_TIME).state == STATE_UNKNOWN
    registry = er.async_get(hass)
    device = registry.async_get("conversation.assistant").device_id
    for entity_id, key in ((MODEL, "language_model"), (OUTCOME, "last_outcome"), (REPLY_TIME, "last_reply_time")):
        registered = registry.async_get(entity_id)
        assert registered.unique_id == f"{entry.entry_id}_{key}" and registered.device_id == device
        assert registered.entity_category is EntityCategory.DIAGNOSTIC


async def test_outcome_and_reply_time_follow_each_request(hass):
    entry = await setup_entry(hass)
    await say(hass, "what time is it")
    assert hass.states.get(OUTCOME).state == "answer"
    reply = hass.states.get(REPLY_TIME)
    assert int(reply.state) == entry.runtime_data.recent[-1]["milliseconds"]
    assert reply.attributes["unit_of_measurement"] == "ms"
    assert reply.attributes["device_class"] == "duration" and reply.attributes["state_class"] == "measurement"
    await say(hass, "turn on the submarine")
    assert hass.states.get(OUTCOME).state == entry.runtime_data.recent[-1]["decision"] != "answer"
    assert hass.states.get(OUTCOME).state in hass.states.get(OUTCOME).attributes["options"]


async def test_a_failed_request_is_reported_as_an_error(hass):
    entry = await setup_entry(hass)
    with patch.object(entry.runtime_data.pipeline, "ahandle", side_effect=RuntimeError("boom")):
        await say(hass, "what time is it")
    assert hass.states.get(OUTCOME).state == "error"


async def test_models_are_named_without_addresses_keys_or_what_was_said(hass):
    clients = {"ollama": ScriptedLLM([], name="ollama:tiny:2b", chat_replies=["A reply nobody should record."]),
               "openai": ScriptedLLM([], name="openai:/home/someone/models/spare.gguf")}
    options = {CONF_PRIMARY: {CONF_PROVIDER: "ollama", CONF_URL: "http://llm.example:11434", CONF_MODEL: "tiny:2b"},
               CONF_FALLBACK: {CONF_PROVIDER: "openai", CONF_URL: "http://spare.example/v1", CONF_MODEL: "spare",
                               "api_key": "s3cret"}}
    with patch("custom_components.fortify_assist.runtime.build_client",
               side_effect=lambda cfg, transport: clients[cfg[CONF_PROVIDER]]):
        await setup_entry(hass, **options)
    state = hass.states.get(MODEL)
    assert state.state == "tiny:2b"
    assert state.attributes["provider"] == "ollama"
    assert state.attributes["fallback_provider"] == "openai" and state.attributes["fallback_model"] == "spare.gguf"
    await say(hass, "tell me a joke about zebras")
    assert hass.states.get(OUTCOME).state == "chat"
    published = str([hass.states.get(e).as_dict() for e in (MODEL, OUTCOME, REPLY_TIME)])
    for private in ("zebras", "nobody should record", "llm.example", "spare.example", "s3cret", "someone"):
        assert private not in published


@pytest.mark.parametrize(("given", "shown"), [
    ("qwen:2b", "qwen:2b"), ("vendor/model-7b", "vendor/model-7b"), ("/srv/models/a.gguf", "a.gguf"),
    ("C:\\models\\b.bin", "b.bin"), ("~/models/c", "c"), ("models/d.gguf", "d.gguf")])
def test_a_model_known_by_its_file_path_is_shown_by_file_name(given, shown):
    assert model_name(given) == shown


async def test_the_last_request_is_shown_again_after_a_reload(hass, hass_storage):
    entry = await setup_entry(hass)
    await say(hass, "what time is it")
    before = hass.states.get(REPLY_TIME).state
    await entry.runtime_data.store.async_save(list(entry.runtime_data.recent))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(OUTCOME).state == "answer" and hass.states.get(REPLY_TIME).state == before
    await say(hass, "turn on the submarine")  # the reloaded sensors are listening, once
    assert hass.states.get(OUTCOME).state == entry.runtime_data.recent[-1]["decision"]
