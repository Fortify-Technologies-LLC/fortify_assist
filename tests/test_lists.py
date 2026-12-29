"""Adding to to-do and shopping lists by the name people actually say, not only the exact one."""
import asyncio
from datetime import datetime

import pytest

from fortify_core import Pipeline
from fortify_core.types import Entity, Kind
from fortify_eval.cli import DEFAULT_HOUSE
from fortify_eval.house import load_house

LISTS = [
    Entity("todo.shopping_list", "Shopping list", aliases=["Grocery List"]),
    Entity("todo.workbench", "Workbench Task List", aliases=["shop list", "bench tasks"]),
    Entity("todo.sam", "Sam's Task List", aliases=["my list", "my task list"]),
    Entity("todo.pantry", "Pantry"),
]


def pipe(lists=LISTS):
    house = load_house(DEFAULT_HOUSE)
    house.lists = {e.id: e for e in lists}
    return Pipeline(house, now=lambda: datetime(2026, 12, 13, 12, 0))


def talk(p, said, area=None):
    return asyncio.run(p.ahandle(said, area, "c", "s"))


@pytest.mark.parametrize("said, target, item", [
    ("Add new drill bits to the workbench To Do List.", "todo.workbench", "new drill bits"),
    ("add new drill bits to the work bench to-do list", "todo.workbench", "new drill bits"),
    ("put sandpaper on the workbench list", "todo.workbench", "sandpaper"),
    ("add sandpaper to the bench tasks", "todo.workbench", "sandpaper"),
    ("add milk to the shopping list", "todo.shopping_list", "milk"),
    ("can you add eggs to my grocery list please", "todo.shopping_list", "eggs"),
    ("add call the dentist to Sam's to do list", "todo.sam", "call the dentist"),
    ("add go to the bank to my list", "todo.sam", "go to the bank"),
    ("add rice to pantry", "todo.pantry", "rice"),
])
def test_items_go_on_the_list_that_was_meant(said, target, item):
    out = talk(pipe(), said)
    assert out.kind is Kind.ACTION
    assert [(a.service, a.entity_id, a.data_dict()) for a in out.actions] == [("todo.add_item", target, {"item": item})]
    assert item.lower() in out.message.lower()


def test_a_list_that_does_not_exist_names_the_ones_that_do():
    out = talk(pipe(), "add a hammer to the garden to do list")
    assert out.kind is Kind.ANSWER and not out.actions
    assert "Workbench Task List" in out.message and "Shopping list" in out.message


def test_the_only_list_is_the_list():
    out = talk(pipe([LISTS[0]]), "add bread to the to do list")
    assert [a.entity_id for a in out.actions] == ["todo.shopping_list"]


def test_an_unclear_list_asks_instead_of_guessing():
    lists = [Entity("todo.a", "Home Tasks"), Entity("todo.b", "Home Tasks List")]
    out = talk(pipe(lists), "add paint to the home task list")
    assert out.kind is Kind.ANSWER and not out.actions


@pytest.mark.parametrize("said", ["put Netflix on the TV", "put some music on in the kitchen",
                                  "add the kitchen lights to the scene", "put the lamp on"])
def test_other_requests_are_not_lists(said):
    out = talk(pipe(), said, area="kitchen")
    assert not any(a.service == "todo.add_item" for a in out.actions)


def test_without_lists_a_list_request_is_still_handed_to_home_assistant():
    out = talk(pipe([]), "add milk to the shopping list")
    assert out.kind is Kind.CHAT and out.handoff


def test_lists_are_never_devices():
    p = pipe()
    assert "todo.workbench" not in p.house.entities
    assert not any(a.entity_id.startswith("todo.") for a in talk(p, "turn off everything").actions)
