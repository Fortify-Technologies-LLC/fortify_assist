"""To-do and shopping lists: "add milk to the shopping list", "put sandpaper on the workbench to do list".

Home Assistant's own Assist only finds a list by its exact name or alias, so "the workbench to do list" misses a
list called "Workbench Task List". Here the words that only say "it is a list" (list, to do, tasks, my, the) are
set aside on both sides, and what is left is matched loosely.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .text import normalize, phrase_sim
from .types import Entity

# "add X to Y", "put X on Y", "can you add X to Y please"
ADD = re.compile(r"^(?:(?:please|hey|ok|okay|so|and|also|now|can you|could you|would you|will you|go ahead and)"
                 r"[\s,]+)*(?:add|put|stick|throw|pop|write down|write|jot down|jot|note down|note)\s+(?P<rest>.+?)"
                 r"(?:[\s,]+please)?[\s.!?]*$", re.I)
# where the item may end and the list begin; the "to" of "to do list" is never one. Every place is tried, so
# an item with "to" in it ("add go to the bank to my list") keeps it.
SPLIT = re.compile(r"\s+(?:to|on|onto|in|into)\s+(?!do\b|dos\b)", re.I)
# words that say "a list" without saying which one
LIST_WORDS = {"list", "lists", "to", "do", "todo", "todos", "task", "tasks", "checklist", "the", "my", "our", "a"}
# a list phrase must end like a list, unless it is a list's whole name ("add eggs to inventory")
LIST_END = re.compile(r"\b(?:list|lists|to ?dos?|tasks|checklist)$")
THRESHOLD = 0.85


@dataclass(frozen=True)
class ListRequest:
    item: str
    said: str  # the list as it was said, normalised
    matches: tuple[Entity, ...]  # one: add it there; several: ask; none: say which lists there are


def _key(phrase: str) -> tuple[str, ...]:
    return tuple(w for w in normalize(phrase).split() if w not in LIST_WORDS)


def _score(said: tuple[str, ...], name: tuple[str, ...]) -> float:
    if not said or not name:
        return 1.0 if said == name else 0.0
    if "".join(said) == "".join(name):  # "work bench" / "workbench"
        return 1.0
    return phrase_sim(said, name)


def ask(utterance: str, lists: list[Entity]) -> ListRequest | None:
    """None when this is not about adding to a list."""
    m = ADD.match(utterance.strip())
    if not m or not lists:
        return None
    rest = m["rest"]
    unknown = None
    for split in SPLIT.finditer(rest):  # the first place that names a list wins
        found = _match(rest[:split.start()].strip(" ,"), rest[split.end():], lists)
        if found is not None and found.matches:
            return found
        unknown = found or unknown  # nothing matched: report the last list-like phrase
    return unknown


def _match(item: str, phrase: str, lists: list[Entity]) -> ListRequest | None:
    said = normalize(phrase)
    if not item or not said:
        return None
    whole = {normalize(n): e for e in lists for n in (e.name, *e.aliases)}
    if said in whole:
        return ListRequest(item, said, (whole[said],))
    if not LIST_END.search(said):
        return None  # "put Netflix on the TV" is not a list
    key = _key(said)
    scored: dict[str, tuple[float, Entity]] = {}
    for e in lists:
        best = max(_score(key, _key(n)) for n in (e.name, *e.aliases))
        scored[e.id] = (best, e)
    if not key:  # "my list", "the to do list": the one list, or the one called just "my list"
        found = [e for s, e in scored.values() if s >= THRESHOLD]
        if not found and len(lists) == 1:
            found = list(lists)
        return ListRequest(item, said, tuple(found))
    top = max(s for s, _ in scored.values())
    found = [e for s, e in scored.values() if s >= THRESHOLD and s == top]
    return ListRequest(item, said, tuple(found))
