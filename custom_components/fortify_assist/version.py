"""Says when an update is installed but not running yet.

Installing an update only replaces the files: Home Assistant keeps running the version it loaded until it restarts.
The version is read from manifest.json once, when Fortify Assist first loads, and the file is checked again every few
minutes. When the file is newer, a repair asks for a restart.
"""
from __future__ import annotations

import json
from datetime import timedelta
from functools import partial
from pathlib import Path

from awesomeversion import AwesomeVersion, AwesomeVersionException
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval

from .const import DOMAIN

MANIFEST = Path(__file__).with_name("manifest.json")
ISSUE = "restart_required"
CHECK_EVERY = timedelta(minutes=10)
LOADED = "loaded_version"


def read_version(path: Path = MANIFEST) -> str | None:
    try:
        version = json.loads(path.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return str(version) if version else None


def newer(installed: str | None, loaded: str | None) -> bool:
    if not installed or not loaded:
        return False
    try:
        return AwesomeVersion(installed) > AwesomeVersion(loaded)
    except AwesomeVersionException:
        return False


def loaded_version(hass: HomeAssistant) -> str | None:
    return hass.data.get(DOMAIN, {}).get(LOADED)


async def async_remember_loaded(hass: HomeAssistant) -> str | None:
    """The version running now: read the first time Fortify Assist loads, kept until Home Assistant restarts."""
    data = hass.data.setdefault(DOMAIN, {})
    if LOADED not in data:
        data[LOADED] = await hass.async_add_executor_job(read_version)
    return data[LOADED]


async def async_check(hass: HomeAssistant, *_) -> None:
    loaded = loaded_version(hass)
    installed = await hass.async_add_executor_job(read_version)
    if newer(installed, loaded):
        ir.async_create_issue(
            hass, DOMAIN, ISSUE, is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key=ISSUE,
            translation_placeholders={"version": str(installed), "loaded": str(loaded)})
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE)


def watch(hass: HomeAssistant):
    """Check the files every few minutes; returns the function that stops checking."""
    return async_track_time_interval(hass, partial(async_check, hass), CHECK_EVERY)
