"""Everyday requests that a live home got wrong (December 2026), rebuilt on the synthetic test house."""
import asyncio
from datetime import datetime

import pytest

from fortify_core import Pipeline
from fortify_core.chat import Chatter
from fortify_core.llm import ScriptedLLM
from fortify_core.persona import Persona
from fortify_core.responses import Responder
from fortify_core.text import normalize
from fortify_core.types import Entity, Kind
from fortify_eval.cli import DEFAULT_HOUSE
from fortify_eval.house import load_house

NOW = datetime(2026, 12, 13, 20, 0)
UNSURE = "I'm not sure about that one. Could you ask another way?"


def pipe():
    return Pipeline(load_house(DEFAULT_HOUSE), now=lambda: NOW)


def talk(p, *said, area=None, key="s"):
    return [asyncio.run(p.ahandle(t, area, "c", key)) for t in said]


def acts(out):
    return sorted((a.service, a.entity_id, tuple(sorted(a.data_dict().items()))) for a in out.actions)


def lights_in(p, area):
    return sorted(e.id for e in p.house.entities.values() if e.domain == "light" and e.area == area and e.available)


# ---- brightness said as a word -------------------------------------------------------------

def test_their_brightness_means_the_lights_just_named():
    p = pipe()
    out = talk(p, "turn on the office lights and set their brightness to 100%", area="bedroom")[0]
    office = lights_in(p, "office")
    assert {a.entity_id for a in out.actions} == set(office)
    assert all(a.data_dict().get("brightness_pct") == 100 for a in out.actions if a.data_dict())
    assert any(a.data_dict().get("brightness_pct") == 100 for a in out.actions)


def test_the_brightness_alone_means_the_lights_just_talked_about():
    p = pipe()
    talk(p, "turn on the office lights", area="bedroom")
    out = talk(p, "set the brightness to 40%", area="bedroom")[0]
    assert out.kind is Kind.ACTION
    assert {a.entity_id for a in out.actions} == set(lights_in(p, "office"))
    assert {a.data_dict()["brightness_pct"] for a in out.actions} == {40}


def test_the_brightness_alone_with_nothing_before_means_this_room():
    p = pipe()
    out = talk(p, "set the brightness to 30 percent", area="office")[0]
    assert {a.entity_id for a in out.actions} == set(lights_in(p, "office"))


@pytest.mark.parametrize("said", ["set the brightness of the bedroom lamp to 30%", "set the bedroom lamp's brightness to 30%",
                                  "bedroom lamp brightness to 30 percent", "set brightness to 30 percent in the bedroom"])
def test_brightness_of_a_named_light(said):
    out = talk(pipe(), said, area="office")[0]
    assert out.kind is Kind.ACTION and out.actions
    assert all(a.data_dict().get("brightness_pct") == 30 for a in out.actions)
    assert all(a.entity_id.startswith("light.bedroom") for a in out.actions)


# ---- music in a named room ------------------------------------------------------------------

def playing(p, *ids):
    for i in ids:
        p.house.entities[i].state = "playing"
    return p


@pytest.mark.parametrize("said", ["pause the music in the kitchen", "stop the music in the kitchen",
                                  "stop the music on the kitchen speaker"])
def test_a_named_room_is_the_only_place_paused(said):
    p = playing(pipe(), "media_player.kitchen_speaker", "media_player.bar_speaker")
    out = talk(p, said)[0]  # said from a phone: no room of its own
    assert acts(out) == [("media_player.media_pause", "media_player.kitchen_speaker", ())]


def test_nothing_playing_in_the_named_room_pauses_nothing_elsewhere():
    p = playing(pipe(), "media_player.bar_speaker")
    out = talk(p, "pause the music in the kitchen")[0]
    assert not out.actions


def test_with_no_room_named_several_players_still_ask():
    p = playing(pipe(), "media_player.kitchen_speaker", "media_player.bar_speaker")
    assert talk(p, "pause the music")[0].kind is Kind.CLARIFY


# ---- apps and floors ------------------------------------------------------------------------

def test_turn_on_an_app_on_a_tv_opens_the_app():
    p = pipe()
    tv = next(e for e in p.house.entities.values() if e.domain == "media_player" and "tv" in e.name.lower())
    out = talk(p, f"turn on Netflix on the {tv.name}")[0]
    assert out.kind is Kind.ACTION and out.actions[0].data_dict().get("media_content_type") == "app"


@pytest.mark.parametrize("said, want", [("1st floor lights", "first floor lights"), ("the 2nd bedroom", "second bedroom")])
def test_written_ordinals_read_as_words(said, want):
    assert normalize(said) == want


# ---- what a small model must never say aloud --------------------------------------------------

@pytest.mark.parametrize("reply", [
    "I cannot provide information on illegal acts, violence, or hate speech.",
    "I cannot fulfill requests involving sexually explicit content or erotica.",
    "I am sorry, I cannot assist with that request as it violates safety guidelines.",
    "My programming strictly forbids me from cursing.",
    "I am an artificial intelligence created to assist, not a human being.",
])
def test_canned_refusals_to_overheard_talk_are_not_spoken(reply):
    chat = Chatter(Persona(), Responder(Persona()), [ScriptedLLM([], chat_replies=[reply])])
    assert asyncio.run(chat.reply([], "the casserole needs more salt", NOW, [])) == UNSURE


def test_an_ordinary_reply_is_still_spoken():
    chat = Chatter(Persona(), Responder(Persona()), [ScriptedLLM([], chat_replies=["Bulgogi is marinated beef."])])
    assert asyncio.run(chat.reply([], "what is bulgogi", NOW, [])) == "Bulgogi is marinated beef."


# ---- questions and small talk get a chat reply, not "which device or room?" --------------------

CHAT = '{"decision": "chat", "clauses": []}'


def routed(said, area=None):
    """(outcome, routing calls made, what the chat step would say without a model: None means the model answers)."""
    llm = ScriptedLLM(lambda system, user: CHAT)
    p = Pipeline(load_house(DEFAULT_HOUSE), llm_tiers=[llm], now=lambda: NOW)
    out = asyncio.run(p.ahandle(said, area, "c", "s"))
    return out, len(llm.prompts), p.chat_plan(said, area, model_chat=out.model_chat)


def reply_to(p, said):
    out = talk(p, said)[0]
    if out.kind is Kind.CHAT and not out.message:
        return p.chat_plan(said, model_chat=out.model_chat) or "<the model answers>"
    return out.message


@pytest.mark.parametrize("said", [
    "I'm sorry, can you tell me it one more time? What's the speed of light again?",
    "I'm just asking you a question. What is the speed of light?",
    "How are you doing today?", "How's it going tonight?", "What should we do right now?",
    "Tell me a joke about lamps."])
def test_questions_and_small_talk_get_a_chat_reply(said):
    out, _, planned = routed(said)
    assert out.kind is Kind.CHAT and not out.message and planned is None


@pytest.mark.parametrize("said", ["I'm just asking you a question. What is the speed of light?",
                                  "What's the speed of light again?", "Who invented the light bulb?"])
def test_plain_conversation_makes_one_model_call_not_two(said):
    assert routed(said)[1] == 0


def test_the_models_chat_call_is_trusted_unless_the_homes_own_names_come_up():
    out, calls, planned = routed("Tell me a joke about lamps.")
    assert calls == 1 and out.model_chat and planned is None
    p = pipe()
    assert not p.home_talk("tell me a joke about lamps", own_only=True)
    assert p.home_talk("tell me a joke about the kitchen", own_only=True)


@pytest.mark.parametrize("said", ["I love the lights in the kitchen.", "blah the kitchen lights", "is it on", "a",
                                  "the kitchen lights are -5 percent brighter than yesterday"])
def test_a_question_or_remark_never_asks_which_device(said):
    assert "Which device" not in reply_to(pipe(), said)


@pytest.mark.parametrize("said", ["turn the blah kitchen thing", "turn it off", "please turn them",
                                  "set the kitchen lights to -5 percent"])
def test_a_request_cut_short_still_asks_which_device(said):
    assert "Which device" in reply_to(pipe(), said)


@pytest.mark.parametrize("said", ["how are you doing today", "what are you up to tonight", "what are you doing right now"])
def test_today_tonight_and_right_now_are_not_news(said):
    assert pipe().chat_plan(said) is None


def test_a_reply_that_cannot_be_spoken_asks_which_device_only_after_a_command():
    p, claim = Persona(), "I've turned the lights off for you."

    def ask(said, **kw):
        chat = Chatter(p, Responder(p), [ScriptedLLM([], chat_replies=[claim])])
        return asyncio.run(chat.reply([], said, NOW, [], None, **kw))

    assert "Which device" in ask("turn the thing off", home_request=True, command=True)
    assert "Which device" not in ask("why are the lights off", home_request=True)
    assert ask("what is the speed of light") == UNSURE
