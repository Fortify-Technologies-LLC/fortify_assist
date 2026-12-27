"""Home Assistant's side of two things about sentence triggers.

1. The `fortify_assist.handle` action: a sentence-triggered automation that finds a request is not its
   own (the "room" is really a speaker, or the sentence was mis-parsed) hands it to Fortify Assist,
   with the speaker that heard it, and speaks the answer. Without it the request is lost, because Home
   Assistant offers sentences to sentence triggers before any conversation agent.
2. A repair for each sentence-triggered automation that can stop without an answer, which makes Home
   Assistant say "Done" although nothing happened.
"""
from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.components import conversation
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import (CoreState, Event, HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse,
                                callback)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .core.triggers import silent_stops

_LOGGER = logging.getLogger(__name__)

SERVICE_HANDLE = "handle"
ISSUE_PREFIX = "silent_sentence_trigger_"
DATA_TRIGGER_CHECK = f"{DOMAIN}_trigger_check"
EVENT_AUTOMATION_RELOADED = "automation_reloaded"
HANDOFF_EXAMPLE = (
    "- action: fortify_assist.handle\n"
    "  data:\n"
    '    text: "{{ trigger.sentence }}"\n'
    '    device_id: "{{ trigger.device_id }}"\n'
    "  response_variable: handed\n"
    '- set_conversation_response: "{{ handed.speech }}"'
)

HANDLE_SCHEMA = vol.Schema({
    vol.Required("text"): cv.string,
    vol.Optional("agent_id"): cv.entity_id,
    vol.Optional("device_id"): vol.Any(cv.string, None),
    vol.Optional("satellite_id"): vol.Any(cv.entity_id, None),
    vol.Optional("conversation_id"): vol.Any(cv.string, None),
    vol.Optional("language"): cv.string,
})


def _fortify_agents(hass: HomeAssistant) -> list[str]:
    ent_reg = er.async_get(hass)
    return sorted(e.entity_id for e in ent_reg.entities.values()
                  if e.platform == DOMAIN and e.domain == "conversation" and not e.disabled_by)


@callback
def async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_HANDLE):
        return

    async def handle(call: ServiceCall) -> ServiceResponse:
        agents = _fortify_agents(hass)
        agent_id = call.data.get("agent_id")
        if agent_id is None:
            if not agents:
                raise ServiceValidationError("No Fortify Assist agent is set up.")
            agent_id = agents[0]
        elif agent_id not in agents:
            raise ServiceValidationError(f"{agent_id} is not a Fortify Assist agent.")
        # Calling the agent directly skips the sentence triggers, so a hand-off can never loop back.
        result = await conversation.async_converse(
            hass, call.data["text"], call.data.get("conversation_id"), call.context,
            language=call.data.get("language"), agent_id=agent_id,
            device_id=call.data.get("device_id") or None, satellite_id=call.data.get("satellite_id") or None)
        speech = ((result.response.speech or {}).get("plain") or {}).get("speech") or ""
        return {"speech": speech, "conversation_id": result.conversation_id,
                "continue_conversation": bool(result.continue_conversation)}

    hass.services.async_register(DOMAIN, SERVICE_HANDLE, handle, schema=HANDLE_SCHEMA,
                                 supports_response=SupportsResponse.ONLY)


def _automation_configs(hass: HomeAssistant) -> dict[str, tuple[str, dict]]:
    """entity_id -> (name, raw config) for every loaded automation. Empty if Home Assistant changes its insides."""
    component = hass.data.get("automation")
    out: dict[str, tuple[str, dict]] = {}
    for entity in list(getattr(component, "entities", None) or []):
        raw = getattr(entity, "raw_config", None)
        if isinstance(raw, dict):
            out[entity.entity_id] = (entity.name or entity.entity_id, raw)
    return out


@callback
def async_check_sentence_triggers(hass: HomeAssistant) -> None:
    """Raise a repair for each sentence trigger that can answer "Done" without doing anything; clear the rest."""
    try:
        configs = _automation_configs(hass)
    except Exception:  # a check that cannot run must never stop the assistant
        _LOGGER.debug("Could not read automations to check sentence triggers", exc_info=True)
        return
    wanted: set[str] = set()
    for entity_id, (name, raw) in configs.items():
        stops = silent_stops(raw)
        if not stops:
            continue
        issue_id = ISSUE_PREFIX + entity_id.removeprefix("automation.")
        wanted.add(issue_id)
        ir.async_create_issue(
            hass, DOMAIN, issue_id, is_fixable=False, is_persistent=False, severity=ir.IssueSeverity.WARNING,
            translation_key="silent_sentence_trigger",
            translation_placeholders={"name": str(name), "entity_id": entity_id,
                                      "step": ", ".join(s.reason for s in stops),
                                      "example": HANDOFF_EXAMPLE})
    issues = ir.async_get(hass).issues
    for domain, issue_id in list(issues):
        if domain == DOMAIN and issue_id.startswith(ISSUE_PREFIX) and issue_id not in wanted:
            ir.async_delete_issue(hass, DOMAIN, issue_id)


@callback
def async_start_trigger_check(hass: HomeAssistant) -> None:
    """Check once Home Assistant has started and after every automation reload. Once per Home Assistant."""
    if hass.data.get(DATA_TRIGGER_CHECK):
        return

    @callback
    def check(_event: Event | None = None) -> None:
        async_check_sentence_triggers(hass)

    unsubs = [hass.bus.async_listen(EVENT_AUTOMATION_RELOADED, check)]
    if hass.state is CoreState.running:
        check()
    else:
        unsubs.append(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, check))
    hass.data[DATA_TRIGGER_CHECK] = unsubs


@callback
def async_stop_trigger_check(hass: HomeAssistant) -> None:
    for unsub in hass.data.pop(DATA_TRIGGER_CHECK, None) or []:
        try:
            unsub()
        except ValueError:  # the once-listener already fired
            pass
