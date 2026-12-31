"""Home Assistant adapters for the pure-Python core: web transport and service backend."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .core.executor import StateInfo
from .core.llm import LLMError, Transport

_LOGGER = logging.getLogger(__name__)
SCRIPT_WAIT = 6.0  # how long a script may take to say what it found ("security check") before we answer anyway
REPLY_KEYS = ("speech", "text", "message", "answer", "reply")


def spoken_reply(response: Any) -> str | None:
    """The words a script handed back for saying out loud, if any: its stop response's speech or text."""
    if isinstance(response, str):
        return response.strip() or None
    if isinstance(response, dict):
        for key in REPLY_KEYS:
            value = response.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def make_transport(hass: HomeAssistant) -> Transport:
    """LLM HTTP calls go through Home Assistant's shared web session."""
    session = async_get_clientsession(hass)

    async def transport(method: str, url: str, payload: dict | None, headers: dict[str, str], timeout: float) -> Any:
        try:
            async with session.request(method, url, json=payload, headers=headers,
                                       timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                resp.raise_for_status()
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            raise LLMError(f"model server unreachable ({type(exc).__name__})") from exc  # never the address: it lands in diagnostics

    return transport


class HaBackend:
    """Lets the core executor call services and read states."""

    def __init__(self, hass: HomeAssistant, context: Context | None = None):
        self.hass, self.context = hass, context
        self.replies: dict[str, str] = {}  # script entity id -> what it said it found

    async def call_service(self, service: str, entity_id: str, data: dict[str, Any]) -> None:
        domain, _, name = service.partition(".")
        data = {k: list(v) if isinstance(v, tuple) else v for k, v in data.items()}  # HA's lists, not our frozen tuples
        if service == "script.turn_on" and not data and entity_id.startswith("script."):
            await self._run_script(entity_id)
            return
        await self.hass.services.async_call(domain, name, {ATTR_ENTITY_ID: entity_id, **data},
                                            blocking=True, context=self.context)

    async def _run_script(self, entity_id: str) -> None:
        """Run a script itself rather than just starting it, so a report it returns ("all doors are locked") can be
        said. A script still busy after a few seconds keeps running; the usual reply is given meanwhile."""
        call = self.hass.services.async_call("script", entity_id.split(".", 1)[1], {}, blocking=True,
                                             context=self.context, return_response=True)
        task = self.hass.async_create_task(call, f"fortify_assist {entity_id}")
        done, _pending = await asyncio.wait({task}, timeout=SCRIPT_WAIT)
        if not done:
            task.add_done_callback(_log_failure)
            return
        if (text := spoken_reply(task.result())) is not None:  # a failing script raises here, like any service
            self.replies[entity_id] = text

    def get_state(self, entity_id: str) -> StateInfo | None:
        state = self.hass.states.get(entity_id)
        return StateInfo(state.state, dict(state.attributes)) if state else None


def _log_failure(task: asyncio.Task) -> None:
    if not task.cancelled() and (exc := task.exception()) is not None:
        _LOGGER.warning("A script started by voice failed: %s", exc)
