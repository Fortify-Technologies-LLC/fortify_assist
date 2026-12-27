"""Sentence triggers that stop without an answer make Home Assistant say "Done" for nothing."""
from fortify_core.triggers import has_sentence_trigger, silent_stops

TRIGGER = [{"trigger": "conversation", "command": ["play {query} (in|on) [the] {room}"]}]


def auto(actions, triggers=TRIGGER):
    return {"alias": "Music", "triggers": triggers, "actions": actions}


def test_the_music_automation_that_swallowed_play_on_the_portable_speaker():
    # the shape of the real automation: an unknown "room" (a speaker's name) stops with no answer
    config = auto([
        {"variables": {"final_area": "{{ ... }}"}},
        {"alias": "Bail out if the room is not really a room", "if": [{"condition": "template", "value_template": "x"}],
         "then": [{"if": [{"condition": "template", "value_template": "is_here"}],
                   "then": [{"set_conversation_response": "Name the room"}]},
                  {"stop": "Room not recognised for music"}]},
        {"action": "script.play_music_anywhere"},
        {"set_conversation_response": "Right away"},
    ])
    stops = silent_stops(config)
    assert [s.reason for s in stops] == ["Room not recognised for music"]
    assert stops[0].path == "actions/1/then/1"


def test_a_hand_off_before_the_stop_is_fine():
    config = auto([{"if": [], "then": [
        {"action": "fortify_assist.handle", "data": {"text": "{{ trigger.sentence }}"}, "response_variable": "handed"},
        {"set_conversation_response": "{{ handed.speech }}"},
        {"stop": "handed over"}]}])
    assert silent_stops(config) == []


def test_an_answer_set_earlier_on_the_path_counts():
    config = auto([{"set_conversation_response": "On it"}, {"if": [], "then": [{"stop": "done"}]}])
    assert silent_stops(config) == []


def test_choose_default_and_else_are_walked():
    config = auto([{"choose": [{"conditions": [], "sequence": [{"stop": "no player"}]}],
                    "default": [{"set_conversation_response": "ok"}]},
                   {"if": [], "then": [{"set_conversation_response": "a"}], "else": [{"stop": "nothing to do"}]}])
    assert [s.reason for s in silent_stops(config)] == ["no player", "nothing to do"]


def test_answers_on_every_branch_cover_the_steps_after():
    config = auto([{"if": [], "then": [{"set_conversation_response": "a"}], "else": [{"set_conversation_response": "b"}]},
                   {"stop": "end"}])
    assert silent_stops(config) == []


def test_error_stops_and_disabled_steps_are_not_silent():
    config = auto([{"stop": "bad", "error": True}, {"stop": "x", "enabled": False}])
    assert silent_stops(config) == []
    assert silent_stops(auto([{"stop": "x", "enabled": False}, {"stop": "y"}]))[0].reason == "y"


def test_only_sentence_triggered_automations_are_checked():
    motion = auto([{"stop": "nobody home"}], triggers=[{"trigger": "state", "entity_id": "binary_sensor.motion"}])
    assert silent_stops(motion) == []
    legacy = auto([{"stop": "x"}], triggers=[{"platform": "conversation", "command": "hi"}])
    assert has_sentence_trigger(legacy) and len(silent_stops(legacy)) == 1
    assert silent_stops({"use_blueprint": {"path": "x.yaml"}}) == []
