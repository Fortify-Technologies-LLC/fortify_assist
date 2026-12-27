"""Sentence triggers that can swallow a request and answer "Done".

Home Assistant's voice pipeline offers every sentence to the sentence triggers of automations
before any other conversation agent, Fortify Assist included. When a trigger matches, the agent
never sees the sentence. If that automation then stops without setting a conversation response,
Home Assistant answers its own "Done", although nothing happened.

That is a common pattern: an automation catches "play {query} on {room}", finds that the "room" is
really a speaker ("the portable speaker") or a mis-parse ("put on Back in Black"), and stops. The
person hears "Done" and nothing plays.

This module finds those stops in an automation's config, so the integration can point them out, and
so the automation can hand the sentence to Fortify Assist with `fortify_assist.handle` instead.
It reads plain dicts only and knows nothing about Home Assistant.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SilentStop:
    """A `stop` that a sentence trigger can reach before any conversation response was set."""

    path: str  # where in the config, like "actions/1/then/1"
    reason: str  # the stop's own text, or its alias


def _items(value: Any) -> list:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def has_sentence_trigger(config: Mapping[str, Any]) -> bool:
    for trig in _items(config.get("triggers", config.get("trigger"))):
        if isinstance(trig, Mapping) and (trig.get("trigger") or trig.get("platform")) == "conversation":
            return True
    return False


def _walk(steps: Iterable, path: str, answered: bool, found: list[SilentStop]) -> bool:
    """Walk a sequence of steps. Returns whether a response is certainly set at its end."""
    for i, step in enumerate(steps):
        here = f"{path}/{i}"
        if not isinstance(step, Mapping) or step.get("enabled") is False:
            continue
        if "set_conversation_response" in step:
            answered = True
            continue
        if "stop" in step:
            # a stop that returns a response variable or raises an error is a deliberate answer
            if not answered and "response_variable" not in step and not step.get("error"):
                found.append(SilentStop(here, str(step.get("stop") or step.get("alias") or "stop")))
            return answered  # nothing after a stop runs
        if "if" in step:
            a = _walk(_items(step.get("then")), f"{here}/then", answered, found)
            b = _walk(_items(step.get("else")), f"{here}/else", answered, found)
            answered = answered or (a and b and "else" in step)
            continue
        if "choose" in step:
            results = [_walk(_items(opt.get("sequence")), f"{here}/choose/{j}/sequence", answered, found)
                       for j, opt in enumerate(_items(step.get("choose"))) if isinstance(opt, Mapping)]
            default = _walk(_items(step.get("default")), f"{here}/default", answered, found)
            answered = answered or ("default" in step and default and all(results))
            continue
        if "sequence" in step:
            answered = _walk(_items(step.get("sequence")), f"{here}/sequence", answered, found)
            continue
        if "repeat" in step and isinstance(step["repeat"], Mapping):
            _walk(_items(step["repeat"].get("sequence")), f"{here}/repeat/sequence", answered, found)
            continue
        if "parallel" in step:
            for j, branch in enumerate(_items(step.get("parallel"))):
                inner = branch.get("sequence", [branch]) if isinstance(branch, Mapping) else []
                _walk(_items(inner), f"{here}/parallel/{j}", answered, found)
            continue
    return answered


def silent_stops(config: Mapping[str, Any]) -> list[SilentStop]:
    """The stops of a sentence-triggered automation that leave Home Assistant to say "Done"."""
    if not isinstance(config, Mapping) or not has_sentence_trigger(config):
        return []
    found: list[SilentStop] = []
    _walk(_items(config.get("actions", config.get("action"))), "actions", False, found)
    return found
