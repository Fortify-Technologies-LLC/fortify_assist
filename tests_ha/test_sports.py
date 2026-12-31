"""Team Tracker sensors in a real Home Assistant core: read without being exposed, final scores remembered."""
from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.fortify_assist.const import CONF_AGENT_NAME, DOMAIN

AGENT = "conversation.assistant"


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


async def say(hass, text):
    result = await conversation.async_converse(hass, text, None, Context(), language="en", agent_id=AGENT)
    return result.response.speech["plain"]["speech"]


def team(hass, state="PRE", days=1, team_score=None, opponent_score=None, team_winner=None, registered=True, **extra):
    """A Team Tracker sensor as the integration writes it (only the attributes that matter here)."""
    entity_id = "sensor.cubs"
    if registered:
        er.async_get(hass).async_get_or_create("sensor", "teamtracker", "cubs-1", suggested_object_id="cubs")
    start = (dt_util.utcnow() + timedelta(days=days)).replace(microsecond=0)
    hass.states.async_set(entity_id, state, {
        "friendly_name": "Cubs", "sport": "baseball", "league": "MLB", "team_abbr": "CHC", "opponent_abbr": "MIA",
        "kickoff_in": "in a day", "date": start.isoformat().replace("+00:00", "Z"), "team_name": "Cubs",
        "team_long_name": "Chicago Cubs", "opponent_name": "Marlins", "opponent_long_name": "Miami Marlins",
        "team_homeaway": "home", "team_score": team_score, "opponent_score": opponent_score,
        "team_winner": team_winner, "opponent_winner": None if team_winner is None else not team_winner,
        "quarter": 1, "clock": "", **extra})
    return entity_id


async def test_team_tracker_is_read_without_being_exposed(hass):
    entity_id = team(hass)
    await setup_entry(hass)
    assert not async_should_expose(hass, "conversation", entity_id)
    said = await say(hass, "When do the Cubs play?")
    assert said.startswith("The Cubs play the Marlins at home tomorrow at ")


async def test_a_sensor_set_up_in_yaml_is_found_by_its_attributes(hass):
    team(hass, registered=False)
    await setup_entry(hass)
    assert (await say(hass, "When do the Cubs play")).startswith("The Cubs play")


async def test_an_alias_on_the_sensor_is_a_name_for_the_team(hass):
    entity_id = team(hass)
    er.async_get(hass).async_update_entity(entity_id, aliases={"Cubbies"})
    await setup_entry(hass)
    assert (await say(hass, "When do the Cubbies play")).startswith("The Cubs play")


async def test_the_final_score_is_remembered_after_the_next_game_shows(hass):
    entry = await setup_entry(hass)
    team(hass)
    assert await say(hass, "Did the Cubs win?") == "I don't have the last Cubs score yet."
    team(hass, "POST", days=0, team_score=5, opponent_score=3, team_winner=True)
    await hass.async_block_till_done()
    team(hass, "PRE", days=2)  # Team Tracker moves on to the next game
    await hass.async_block_till_done()
    assert (await say(hass, "Did the Cubs win?")).startswith("The Cubs beat the Marlins 5 to 3")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))  # saved to storage
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)  # and still known after a restart
    await hass.async_block_till_done()
    assert (await say(hass, "Did the Cubs win?")).startswith("The Cubs beat the Marlins 5 to 3")


async def test_a_live_game_and_a_question_before_music(hass):
    team(hass, "IN", days=0, team_score=2, opponent_score=4, quarter=6, clock="Bot 6th")
    await setup_entry(hass)
    assert await say(hass, "Who's winning?") == "Right now, the Cubs are losing 4 to 2 to the Marlins in the bottom of the 6th."


async def test_a_sensor_named_by_its_id_is_called_by_the_teams_name(hass):
    team(hass, "POST", days=0, team_score=4, opponent_score=2, team_winner=True, friendly_name="chi_cubs")
    await setup_entry(hass)
    assert (await say(hass, "Did the Cubs win?")).startswith("The Cubs beat the Marlins 4 to 2")
    hass.states.async_set("sensor.chi_fire", "PRE", {
        "friendly_name": "chi_fire", "sport": "soccer", "team_abbr": "CHI", "opponent_abbr": "LA", "kickoff_in": "",
        "date": (dt_util.utcnow() + timedelta(days=3)).isoformat(), "team_name": "Chicago",
        "team_long_name": "Chicago Fire FC", "opponent_name": "LA Galaxy", "opponent_long_name": "LA Galaxy"})
    assert (await say(hass, "When do Chicago Fire play?")).startswith("Chicago Fire FC play LA Galaxy")


async def test_a_final_remembered_under_an_id_is_said_with_the_teams_name(hass):
    entry = await setup_entry(hass)
    sports = entry.runtime_data.sports
    team(hass, "POST", days=0, team_score=5, opponent_score=3, team_winner=True, friendly_name="chi_cubs")
    from custom_components.fortify_assist.ha_sports import game_from
    from dataclasses import replace
    sports._finals["sensor.cubs"] = replace(game_from(hass.states.get("sensor.cubs")), name="chi_cubs")  # 0.1.9 kept IDs
    team(hass, "PRE", days=2, friendly_name="chi_cubs")
    assert (await say(hass, "Did the Cubs win?")).startswith("The Cubs beat the Marlins 5 to 3")
