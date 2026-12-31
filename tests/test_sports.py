"""Sports questions: recognised narrowly, answered only from what Team Tracker reports, never from a model."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from fortify_core import Pipeline, sports
from fortify_core.chat import system_prompt
from fortify_core.persona import Persona
from fortify_core.responses import Responder
from fortify_core.sports import Game, SportsQuery
from fortify_core.types import Kind
from fortify_eval.cli import DEFAULT_HOUSE
from fortify_eval.house import load_house

ZONE = timezone(timedelta(hours=-6))
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=ZONE)  # a Tuesday morning


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """A kickoff `day` days from NOW at a local time, as Team Tracker gives it (UTC)."""
    return (NOW.replace(hour=hour, minute=minute) + timedelta(days=day)).astimezone(timezone.utc)


UNITED = Game("sensor.manchester_united", "Manchester United", "soccer", "PRE", "Sunderland", at(1, 13, 30), True,
              names=("Man Utd", "Manchester United"), opponent_names=("Sunderland",))
HAWKS = Game("sensor.blackhawks", "Blackhawks", "hockey", "PRE", "Avalanche", at(0, 20), False,
             names=("Blackhawks", "Chicago Blackhawks"), opponent_names=("Avalanche", "Colorado Avalanche"))
CUBS = Game("sensor.cubs", "Cubs", "baseball", "PRE", "Marlins", at(52, 12, 10), False,
            names=("Cubs", "Chicago Cubs"), opponent_names=("Marlins", "Miami Marlins"))
FIRE = Game("sensor.chicago_fire", "Chicago Fire", "soccer", "PRE", "LA Galaxy", at(54, 21), False,
            names=("Chicago", "Chicago Fire FC"), opponent_names=("LA Galaxy",))
TEAMS = [UNITED, HAWKS, CUBS, FIRE]


class Source:
    def __init__(self, games, finals=None):
        self._games, self.finals = list(games), dict(finals or {})

    def games(self):
        return list(self._games)

    def last_final(self, key):
        return self.finals.get(key)


def reply(said, games=TEAMS, finals=None):
    q = sports.ask(said, games)
    assert q is not None, said
    return sports.answer(q, games, (finals or {}).get, NOW, Responder(Persona()).say)


def with_(game, **changes):
    return Game(**{**game.__dict__, **changes})


# ---- recognising the question ---------------------------------------------------------------

@pytest.mark.parametrize("said", ["When do Man United play next?", "When do Man U play?", "When's the next Man Utd game?",
                                  "when do mainchester play", "When does United play?", "who do united play next",
                                  "what time is the manchester united game"])
def test_every_way_of_saying_the_club_finds_it(said):
    assert sports.ask(said, TEAMS) == SportsQuery("next", ("sensor.manchester_united",))


@pytest.mark.parametrize("said, kind, teams", [
    ("What's the score?", "score", ()), ("Who's winning?", "winning", ()),
    ("Did the Blackhawks win?", "result", ("sensor.blackhawks",)), ("Is anyone playing today?", "today", ()),
    ("Are the Hawks playing tonight?", "today", ("sensor.blackhawks",)),
    ("Who won the game last night?", "result", ()), ("what's the avalanche game score", "score", ("sensor.blackhawks",)),
    ("how are the cubs doing", "score", ("sensor.cubs",)), ("is there a game today", "today", ()),
    ("what was the final score of the man u game", "result", ("sensor.manchester_united",)),
])
def test_the_kind_of_question(said, kind, teams):
    q = sports.ask(said, TEAMS)
    assert q is not None and q.kind == kind and q.teams == teams


def test_a_city_name_several_teams_share_means_all_of_them():
    assert set(sports.ask("When do Chicago play?", TEAMS).teams) == {"sensor.blackhawks", "sensor.cubs",
                                                                       "sensor.chicago_fire"}
    assert sports.ask("When does Chicago Fire play?", TEAMS).teams == ("sensor.chicago_fire",)
    assert sports.ask("When do the Chicago Cubs play?", TEAMS).teams == ("sensor.cubs",)


@pytest.mark.parametrize("said", ["play the blues", "play some cubs music", "what's my credit score",
                                  "who is winning the election", "when is my dentist appointment",
                                  "when do the kids play outside", "any sports news", "tell me a joke",
                                  "is the kitchen light on", "turn on the game room lights", "how did we do"])
def test_other_requests_are_not_sports(said):
    assert sports.ask(said, TEAMS) is None


# ---- answers from the sensors only ------------------------------------------------------------

def test_the_next_game_is_said_with_the_real_time():
    assert reply("When do Man U play next?") == "Manchester United play Sunderland at home tomorrow at 1:30 PM."
    assert reply("When do the Blackhawks play?") == "The Blackhawks play the Avalanche away tonight at 8 PM."
    assert reply("when do the cubs play") == "The Cubs play the Marlins away on Friday, February 19 at 12:10 PM."


def test_a_shared_city_name_answers_for_each_team():
    said = reply("When do Chicago play?")
    assert "Blackhawks" in said and "Cubs" in said and "Chicago Fire" in said


def test_nothing_live_says_so_and_gives_the_next_game():
    assert reply("What's the score?") == ("None of your teams are playing right now. "
                                          "The Blackhawks play the Avalanche away tonight at 8 PM.")


def test_a_live_game_gives_the_score_and_where_the_game_is():
    live = with_(HAWKS, state="IN", team_score=2, opponent_score=1, period=2, clock="12:04 - 2nd")
    games = [UNITED, live, CUBS, FIRE]
    assert reply("What's the score?", games) == "Right now, the Blackhawks lead the Avalanche 2 to 1 in the 2nd period."
    assert reply("Who's winning?", games) == ("Right now, the Blackhawks are winning 2 to 1 against the Avalanche "
                                              "in the 2nd period.")
    behind = with_(UNITED, state="IN", team_score=0, opponent_score=1, clock="67'")
    assert reply("Is United winning?", [behind]) == ("Right now, Manchester United are losing 1 to 0 to Sunderland "
                                                      "in the 67th minute.")


def test_a_finished_game_gives_the_result():
    done = with_(HAWKS, state="POST", start=at(-1, 19), team_score=3, opponent_score=2, team_winner=True,
                 opponent_winner=False)
    assert reply("Did the Blackhawks win?", [done]) == "The Blackhawks beat the Avalanche 3 to 2 last night."
    lost = with_(UNITED, state="POST", start=at(0, 9), team_score=0, opponent_score=2)
    assert reply("did man u win", [lost]) == "Manchester United lost 2 to 0 to Sunderland today."
    drew = with_(UNITED, state="POST", start=at(-3, 9), team_score=1, opponent_score=1)
    assert reply("how did united do", [drew]) == "Manchester United drew 1 to 1 with Sunderland on Saturday."


def test_the_last_final_is_remembered_once_the_next_game_shows():
    final = with_(HAWKS, state="POST", start=at(-2, 19), team_score=4, opponent_score=1, team_winner=True)
    assert reply("Did the Blackhawks win?", finals={HAWKS.key: final}) == \
        "The Blackhawks beat the Avalanche 4 to 1 on Sunday."


def test_with_no_next_game_yet_the_last_result_is_given_too():
    done = with_(HAWKS, state="POST", start=at(-1, 14), team_score=4, opponent_score=2, team_winner=True)
    assert reply("Who do the Blackhawks play next?", [done]) == (
        "I don't see an upcoming game for the Blackhawks. The Blackhawks beat the Avalanche 4 to 2 yesterday.")
    gone = with_(HAWKS, state="NOT_FOUND", start=None)  # Team Tracker has moved on: only the remembered final is left
    final = with_(done, start=at(-2, 19))
    assert reply("When do the Blackhawks play next?", [gone], {HAWKS.key: final}) == (
        "I don't see an upcoming game for the Blackhawks. The Blackhawks beat the Avalanche 4 to 2 on Sunday.")
    assert reply("When do the Blackhawks play next?", [gone]) == "I don't see an upcoming game for the Blackhawks."


def test_without_a_remembered_final_it_says_so():
    assert reply("Did the Blackhawks win?") == "I don't have the last Blackhawks score yet."
    assert reply("Who won the game last night?") == "I don't have a final score yet."


def test_a_preseason_placeholder_score_is_never_spoken():
    placeholder = with_(CUBS, team_score=0, opponent_score=0)  # Team Tracker shows 0-0 before spring training
    said = reply("What's the Cubs score?", [placeholder])
    assert "0 to 0" not in said and said.startswith("The Cubs aren't playing right now.")


def test_today():
    assert reply("Is anyone playing today?") == "Today: the Blackhawks play the Avalanche away tonight at 8 PM."
    assert reply("Do the Cubs play today?") == ("The Cubs don't play today. "
                                                "The Cubs play the Marlins away on Friday, February 19 at 12:10 PM.")
    assert reply("any games today", [UNITED, CUBS]).startswith("None of your teams play today.")


def test_a_team_nobody_follows_is_said_so():
    assert reply("When do the Lakers play?") == ("I don't follow Lakers. I follow Manchester United, Blackhawks, "
                                                 "Cubs and Chicago Fire.")


def test_with_no_teams_it_says_how_to_add_them():
    assert "Team Tracker" in reply("What's the score?", [])


def test_a_game_with_nothing_scheduled():
    off = with_(CUBS, state="NOT_FOUND", start=None, opponent="")
    assert reply("When do the Cubs play?", [off]) == "I don't see an upcoming game for the Cubs."


# ---- in the pipeline ----------------------------------------------------------------------------

def pipe(*games, finals=None):
    return Pipeline(load_house(DEFAULT_HOUSE), now=lambda: NOW, sports_source=Source(games or TEAMS, finals))


def test_sports_comes_before_music_and_any_model():
    out = asyncio.run(pipe().ahandle("When do the Cubs play?", None, "c", "s"))
    assert out.kind is Kind.ANSWER and out.message.startswith("The Cubs play the Marlins")
    assert not out.actions


def test_a_music_request_is_still_music():
    out = asyncio.run(pipe().ahandle("play the blues", None, "c", "s"))
    assert "Cubs" not in (out.message or "") and "Marlins" not in (out.message or "")


def test_every_personality_says_the_same_facts():
    live = with_(HAWKS, state="IN", team_score=2, opponent_score=1, period=3)
    for pack in ("neutral", "butler", "secretary", "jokester", "sarcastic"):
        say = Responder(Persona(personality=pack)).say
        q = sports.ask("what's the score", [live])
        assert "the Blackhawks lead the Avalanche 2 to 1 in the 3rd period".lower() in \
            sports.answer(q, [live], {}.get, NOW, say).lower()


def test_the_chat_model_is_told_never_to_guess_a_score():
    for home in (True, False):
        assert "Never guess a sports score" in system_prompt(Persona(), "Friendly.", NOW, [], home=home)


# ---- how games are said -------------------------------------------------------------------------

@pytest.mark.parametrize("sport, period, clock, want", [
    ("hockey", 2, "", "in the 2nd period"), ("hockey", 4, "", "in overtime"), ("basketball", 3, "", "in the 3rd quarter"),
    ("football", 5, "", "in overtime"), ("soccer", 2, "45'+2'", "in stoppage time"), ("soccer", 2, "88'", "in the 88th minute"),
    ("soccer", 1, "HT", "at halftime"), ("baseball", 5, "Top 5th", "in the top of the 5th"),
    ("baseball", 7, "Bot 7th", "in the bottom of the 7th"), ("baseball", 3, "", "in the 3rd inning"),
])
def test_stage_of_a_live_game(sport, period, clock, want):
    assert sports.stage(Game("k", "Team", sport, "IN", period=period, clock=clock)) == want


def test_a_short_form_of_a_name_finds_the_team():
    birds = Game("sensor.cardinals", "Cardinals", "football", "PRE", "Rams", at(5, 15, 25), True,
                 names=("Cardinals", "Arizona Cardinals"), opponent_names=("Rams", "Los Angeles Rams"))
    assert sports.ask("when do the cards play", [birds]).teams == ("sensor.cardinals",)
    assert reply("when do the cards play", [birds]) == "The Cardinals play the Rams at home on Sunday at 3:25 PM."
