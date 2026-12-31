"""Everyday commands from an owner's guide that a live basement test got wrong (December 2026)."""
import asyncio

import pytest

from fortify_core import Pipeline
from fortify_core.music import verb_split
from fortify_core.text import normalize
from fortify_core.types import Entity, House

COLOR = {"supported_color_modes": ["hs"]}


class NoMusic:
    """A music library that finds nothing: music must still never take a command meant for a device."""

    async def search(self, query, artist=None, limit=6):
        return {}

    async def library(self, media_type, limit=25):
        return []


def house(*entities: Entity) -> House:
    areas = {"den": ("Den", "lower"), "game_room": ("Game Room", "lower"), "kitchen": ("Kitchen", "main"),
             "lounge": ("Lounge", "main")}
    return House({"lower": "Lower Level", "main": "Main Floor"}, areas, {e.id: e for e in entities},
                 floor_info={"lower": (0, []), "main": (1, [])})


def run(p: Pipeline, said: str, area: str | None = None):
    return asyncio.run(p.ahandle(said, area, "c", None))


def acts(out) -> list[tuple[str, str]]:
    return sorted((a.service, a.entity_id) for a in out.actions)


DEN = [Entity("light.den_lamp", "Den Lamp", "den", "on", attributes=dict(COLOR, brightness=120)),
       Entity("light.den_ceiling", "Den Ceiling Light", "den", "on", attributes=dict(COLOR, brightness=120)),
       Entity("media_player.den_speaker", "Den Speaker", "den", "idle", attributes={"volume_level": 0.3})]
GAME = [Entity("light.game_strip", "Game Room Strip", "game_room", "off", attributes=COLOR),
        Entity("media_player.game_tv", "Game Room TV", "game_room", "on", device_class="tv"),
        Entity("media_player.game_speaker", "Game Room Speaker", "game_room", "idle", attributes={"volume_level": 0.2})]


# ---- the volume of a room is its speaker, never its lights -------------------------------------

@pytest.mark.parametrize("said, service", [
    ("turn up the volume in the den", "media_player.volume_up"),
    ("turn the volume down in the den", "media_player.volume_down"),
    ("volume up in the den", "media_player.volume_up"),
])
def test_the_volume_in_a_room_is_its_speaker(said, service):
    out = run(Pipeline(house(*DEN, *GAME)), said)
    assert acts(out) == [(service, "media_player.den_speaker")]


def test_the_volume_in_a_room_with_two_players_is_the_one_on_or_asks():
    out = run(Pipeline(house(*DEN, *GAME)), "turn up the volume in the game room")
    assert acts(out) == [("media_player.volume_up", "media_player.game_tv")]  # the TV is on, the speaker idle
    quiet = [Entity(e.id, e.name, e.area, "idle" if e.domain == "media_player" else e.state, attributes=e.attributes)
             for e in GAME]
    out = run(Pipeline(house(*DEN, *quiet)), "turn up the volume in the game room")
    assert not out.actions and "Game Room TV" in out.message and "Game Room Speaker" in out.message


def test_the_volume_on_a_named_device_is_unchanged():
    out = run(Pipeline(house(*DEN, *GAME)), "turn up the volume on the game room tv")
    assert acts(out) == [("media_player.volume_up", "media_player.game_tv")]


def test_turning_up_a_room_is_still_its_lights():
    out = run(Pipeline(house(*DEN, *GAME)), "turn up the den")
    assert {a.entity_id for a in out.actions} == {"light.den_lamp", "light.den_ceiling"}


# ---- "the vacuum" when no vacuum is called that -------------------------------------------------

ROBO = Entity("vacuum.robo", "Robo", "lounge", "docked")
DUSTY = Entity("vacuum.dusty", "Dusty", "den", "docked")
DEAD = Entity("vacuum.zippy", "Zippy", "den", "unavailable")


@pytest.mark.parametrize("said, service", [
    ("start the vacuum", "vacuum.start"), ("turn on the vacuum", "vacuum.start"),
    ("send the robot vacuum home", "vacuum.return_to_base"), ("send the vacuum home", "vacuum.return_to_base"),
    ("pause the robot", "vacuum.pause"), ("start cleaning", "vacuum.start"),
])
def test_the_vacuum_means_the_only_robot(said, service):
    p = Pipeline(house(ROBO, *DEN), music_provider=NoMusic())
    assert acts(run(p, said)) == [(service, "vacuum.robo")]


def test_the_vacuum_means_the_one_that_works():
    p = Pipeline(house(ROBO, DEAD), music_provider=NoMusic())
    assert acts(run(p, "start the vacuum")) == [("vacuum.start", "vacuum.robo")]


def test_two_working_vacuums_ask_which_unless_one_is_on_this_floor():
    p = Pipeline(house(ROBO, DUSTY), music_provider=NoMusic())
    out = run(p, "start the vacuum")
    assert not out.actions and "Robo" in out.message and "Dusty" in out.message
    assert acts(run(p, "start the vacuum", area="game_room")) == [("vacuum.start", "vacuum.dusty")]  # same floor


def test_a_vacuum_called_vacuum_is_still_itself():
    named = Entity("vacuum.hall", "Hall Vacuum", "lounge", "docked")
    p = Pipeline(house(ROBO, named), music_provider=NoMusic())
    assert acts(run(p, "start the hall vacuum")) == [("vacuum.start", "vacuum.hall")]


def test_starting_an_offline_robot_by_name_says_so_and_plays_nothing():
    p = Pipeline(house(DEAD, *DEN), music_provider=NoMusic())
    out = run(p, "start Zippy")
    assert not out.actions and "unavailable" in out.message


def test_start_vacuuming_a_room_is_the_robot():
    p = Pipeline(house(ROBO, *DEN), music_provider=NoMusic())
    assert acts(run(p, "start vacuuming the lounge")) == [("vacuum.start", "vacuum.robo")]


# ---- "start" is music only when music follows -----------------------------------------------------

@pytest.mark.parametrize("said", ["start the vacuum", "start zippy", "start the dishwasher", "start vacuuming the den",
                                  "start the house lights", "start party mode"])
def test_start_with_no_music_is_not_a_music_request(said):
    assert verb_split(normalize(said)) is None


@pytest.mark.parametrize("said, rest", [
    ("start some music", "some music"), ("start the jazz playlist", "jazz playlist"), ("start the radio", "radio"),
    ("start some jazz in the den", "some jazz in den"), ("start classic rock", "classic rock"),
    ("play the house lights", "house lights"),  # "play" is always music; the device check happens later
])
def test_start_before_music_is_still_music(said, rest):
    assert verb_split(normalize(said)) == (rest, None)


# ---- an alias is a name ----------------------------------------------------------------------------

def test_a_room_lights_alias_on_one_light_means_that_light():
    """An owner who aliases one strip "den lights" gets that strip; "the lights in the den" is every light."""
    strip = Entity("light.den_strip", "Den Strip", "den", "off", aliases=["den lights"], attributes=COLOR)
    p = Pipeline(house(strip, *DEN))
    assert acts(run(p, "turn on the den lights")) == [("light.turn_on", "light.den_strip")]
    out = run(p, "turn on the lights in the den")
    assert {a.entity_id for a in out.actions} == {"light.den_strip", "light.den_lamp", "light.den_ceiling"}
