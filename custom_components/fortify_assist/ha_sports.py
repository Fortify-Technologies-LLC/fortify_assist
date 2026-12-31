"""Sports for the core, from Team Tracker sensors already in Home Assistant.

Every Team Tracker sensor is read directly, so nothing has to be exposed to Assist. Team Tracker shows a game's
final score only until the next game is scheduled, so each final score seen is remembered here (and kept across
restarts): "did they win?" can still be answered the next morning.
"""
from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any

from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .core.sports import AFTER, LIVE, Game

_LOGGER = logging.getLogger(__name__)
PLATFORM = "teamtracker"
SIGNATURE = ("team_abbr", "opponent_abbr", "kickoff_in")  # attributes only a Team Tracker sensor has
RAW_ID = re.compile(r"[a-z0-9_]+")  # a sensor named like "chi_cubs" was never given a real name


def _int(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _bool(value) -> bool | None:
    return value if isinstance(value, bool) else None


def _text(value) -> str:
    return "" if value in (None, "None") else str(value).strip()


def is_team_tracker(state: State | None, platforms: dict[str, str] | None = None) -> bool:
    if state is None or state.domain != "sensor":
        return False
    if platforms is not None and platforms.get(state.entity_id) == PLATFORM:
        return True
    return all(k in state.attributes for k in SIGNATURE)


def looks_like_id(name: str, state: State | None = None) -> bool:
    """A name nobody chose: the sensor's ID as typed into Team Tracker, or Home Assistant's fallback from it."""
    return bool(RAW_ID.fullmatch(name)) or (state is not None and name == state.object_id.replace("_", " "))


def team_name(state: State) -> str:
    """The sensor's own name, unless it is just an ID: then the team's name as Team Tracker gives it."""
    name = str(state.name)
    if not looks_like_id(name, state):
        return name
    a = state.attributes
    short, full = _text(a.get("team_name")), _text(a.get("team_long_name"))
    soccer = _text(a.get("sport")).lower() == "soccer"  # "Chicago Fire FC", not "Chicago"
    return (full or short if soccer else short or full) or name


def game_from(state: State, aliases: tuple[str, ...] = ()) -> Game:
    """One Team Tracker sensor as the core sees it. Scores only count once a game has started."""
    a = state.attributes
    sport = _text(a.get("sport")).lower()
    status = state.state.upper()
    started = status in (LIVE, AFTER)
    soccer = sport == "soccer"
    opponent = _text(a.get("opponent_long_name") if soccer else a.get("opponent_name")) or _text(a.get("opponent_name"))
    when = dt_util.parse_datetime(_text(a.get("date"))) if a.get("date") else None
    home = {"home": True, "away": False}.get(_text(a.get("team_homeaway")).lower())
    return Game(
        key=state.entity_id, name=team_name(state), sport=sport, state=status, opponent=opponent,
        start=dt_util.as_utc(when) if when else None, home=home,
        team_score=_int(a.get("team_score")) if started else None,
        opponent_score=_int(a.get("opponent_score")) if started else None,
        team_winner=_bool(a.get("team_winner")) if status == AFTER else None,
        opponent_winner=_bool(a.get("opponent_winner")) if status == AFTER else None,
        period=_int(a.get("quarter")) if status == LIVE else None,
        clock=_text(a.get("clock")) if status == LIVE else "",
        names=tuple(n for n in (_text(a.get("team_name")), _text(a.get("team_long_name")), *aliases) if isinstance(n, str) and n),
        opponent_names=tuple(n for n in (_text(a.get("opponent_name")), _text(a.get("opponent_long_name"))) if n))


def _saved(g: Game) -> dict[str, Any]:
    return {"name": g.name, "sport": g.sport, "opponent": g.opponent, "start": g.start.isoformat() if g.start else None,
            "home": g.home, "team_score": g.team_score, "opponent_score": g.opponent_score,
            "team_winner": g.team_winner, "opponent_winner": g.opponent_winner}


def _restored(key: str, d: dict[str, Any]) -> Game | None:
    try:
        start = dt_util.parse_datetime(d["start"]) if d.get("start") else None
        return Game(key=key, name=str(d.get("name") or key), sport=str(d.get("sport") or ""), state=AFTER,
                    opponent=str(d.get("opponent") or ""), start=start, home=d.get("home"),
                    team_score=_int(d.get("team_score")), opponent_score=_int(d.get("opponent_score")),
                    team_winner=_bool(d.get("team_winner")), opponent_winner=_bool(d.get("opponent_winner")))
    except (KeyError, TypeError, ValueError):
        return None


class HaSports:
    """Implements core.sports.SportsSource."""

    def __init__(self, hass: HomeAssistant, store: Store | None = None):
        self.hass, self.store = hass, store
        self._finals: dict[str, Game] = {}
        self._unsub = None

    async def async_load(self) -> None:
        if self.store is not None and isinstance(saved := await self.store.async_load(), dict):
            for key, d in saved.items():
                if isinstance(d, dict) and (g := _restored(key, d)) is not None:
                    self._finals[key] = g
        for state in self._states():  # a game that ended while Home Assistant was off
            self._remember(game_from(state))

    def start(self) -> None:
        @callback
        def changed(event: Event) -> None:
            new = event.data.get("new_state")
            if new is not None and new.state.upper() == AFTER and is_team_tracker(new, self._platforms()):
                self._remember(game_from(new))

        self._unsub = self.hass.bus.async_listen(EVENT_STATE_CHANGED, changed)

    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

    def _platforms(self) -> dict[str, str]:
        return {e.entity_id: e.platform for e in er.async_get(self.hass).entities.values()
                if e.domain == "sensor" and e.platform == PLATFORM}

    def _states(self) -> list[State]:
        platforms = self._platforms()
        return [s for s in self.hass.states.async_all("sensor") if is_team_tracker(s, platforms)]

    def games(self) -> list[Game]:
        reg = er.async_get(self.hass)
        out = []
        for state in self._states():
            entry = reg.async_get(state.entity_id)
            aliases = tuple(sorted(a for a in entry.aliases if isinstance(a, str))) if entry else ()  # may hold markers
            g = game_from(state, aliases)
            self._remember(g)
            out.append(g)
        return out

    def last_final(self, key: str) -> Game | None:
        final = self._finals.get(key)
        if final is not None and looks_like_id(final.name) and (state := self.hass.states.get(key)) is not None:
            final = replace(final, name=team_name(state))  # remembered before team names replaced raw IDs
        return final

    def _remember(self, g: Game) -> None:
        """Keep a finished game's score: Team Tracker drops it as soon as the next game is scheduled."""
        if g.state != AFTER or g.team_score is None or g.opponent_score is None:
            return
        old = self._finals.get(g.key)
        if old is not None and _saved(old) == _saved(g):
            return
        self._finals[g.key] = g
        if self.store is not None:
            self.store.async_delay_save(lambda: {k: _saved(v) for k, v in self._finals.items()}, 5)
