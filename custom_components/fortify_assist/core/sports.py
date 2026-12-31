"""Sports questions, answered from the home's own Team Tracker sensors: the next game, the score, who won.

What is said comes from the sensors, put in a sentence, never from a model: a small model asked "when do United
play next" makes up a time. A final score is remembered by the source, because Team Tracker shows the next game
as soon as it is scheduled and the last result is gone.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from typing import Callable, Protocol

from .text import normalize, token_sim

LIVE, BEFORE, AFTER = "IN", "PRE", "POST"
COMMAND_START = {"turn", "switch", "set", "dim", "brighten", "open", "close", "lock", "unlock", "start", "stop",
                 "play", "put", "pause", "resume", "activate", "update", "launch", "skip", "shuffle", "queue"}
NEWS = {"news", "headline", "headlines", "article", "articles", "stories", "story"}  # left to the news feeds
# words of a team's name that do not tell one team from another
NAME_STOP = {"st", "saint", "fc", "sc", "afc", "cf", "club", "the", "of", "de", "and", "team", "football", "soccer"}
PEOPLE = {"we", "they", "us", "you", "i", "he", "she", "it", "them", "anyone", "anybody", "everyone", "kids",
          "game", "match", "team", "teams"}
# Spoken short forms: "Man U", "Man Utd", "Man City".
_SHORT = [(re.compile(r"\bman (?=u\b|utd\b|united\b|city\b)"), "manchester "), (re.compile(r"\butd\b"), "united"),
          (re.compile(r"\bmanchester u\b"), "manchester united"), (re.compile(r"\bsaint\b"), "st")]

_GAME_WORDS = r"play|plays|playing|game|games|match|matches|fixture|fixtures|kick ?off|puck drop|first pitch|tip ?off"
GAME = rf"(?:{_GAME_WORDS})"
TEAMISH = r"(?:TEAM|we|they|us)"
RESULT = re.compile(rf"\b(?:did|didn't|did not) {TEAMISH} (?:win|lose|lost|won|tie|draw)\b"
                    rf"|\bhow did {TEAMISH}(?: game| match)? (?:do|go|play|get on)\b"
                    r"|\bwho won\b|\b(?:last|final|latest) (?:score|result|game|match)\b"
                    r"|\bwhat was (?:TEAM )?(?:score|result|final)\b|\bresult of\b|\bfinal score\b"
                    rf"|\b{TEAMISH} (?:win|lose|won|lost)\b")
WINNING = re.compile(rf"\bwho is (?:winning|ahead|leading|up)\b|\b(?:is|are) {TEAMISH} (?:winning|losing|ahead|behind|"
                     r"leading|up|down)\b")
SCORE = re.compile(rf"\bscores?\b|\bhow (?:is|are) {TEAMISH}(?: game| match)? (?:going|doing|getting on)\b"
                   rf"|\bhow is (?:game|match) going\b")
TODAY = re.compile(r"\b(?:today|tonight|this (?:afternoon|evening))\b")
ANYONE = re.compile(rf"\b(?:any|anyone|anybody|who|which|is there|are there)\b.*\b{GAME}\b|\b{GAME}\b.*\b(?:today|tonight)\b")
NEXT = re.compile(rf"\bwhen\b|\bwhat time\b|\b(?:next|upcoming) {GAME}\b"
                  rf"|\bwho (?:do|does|are|is|will) {TEAMISH} (?:play|playing|face|facing)\b"
                  rf"|\b(?:do|does|are|is) {TEAMISH} (?:play|playing)\b|\bTEAM (?:game|match|schedule|fixture)\b"
                  rf"|\bTEAM play\b")
UNKNOWN_TEAM = re.compile(r"\bwhen (?:do|does|are|will) (?P<x>[a-z][a-z ]{1,30}?) (?:play|playing)\b")


@dataclass(frozen=True)
class Game:
    """One followed team and its current (or last remembered) game, as Team Tracker reports it."""
    key: str  # the sensor's entity id
    name: str  # what the household calls the team: the sensor's name ("Manchester United", "Blues")
    sport: str = ""  # "soccer", "hockey", "baseball", "basketball", "football"
    state: str = ""  # PRE (next game known), IN (playing now), POST (just finished), BYE, NOT_FOUND
    opponent: str = ""
    start: datetime | None = None  # timezone-aware
    home: bool | None = None
    team_score: int | None = None
    opponent_score: int | None = None
    team_winner: bool | None = None
    opponent_winner: bool | None = None
    period: int | None = None  # quarter, period or inning number
    clock: str = ""
    names: tuple[str, ...] = field(default=())  # the team's own short and long names, the sensor's aliases
    opponent_names: tuple[str, ...] = field(default=())


class SportsSource(Protocol):
    def games(self) -> list[Game]: ...

    def last_final(self, key: str) -> Game | None: ...  # the last finished game remembered for a team


@dataclass(frozen=True)
class SportsQuery:
    kind: str  # "next", "today", "score", "winning", "result"
    teams: tuple[str, ...] = ()  # the teams named (several when the words fit several, "Chicago"); () for none
    named: str = ""  # a team that was named but is not followed: "the lakers"


# ---- recognising the question ---------------------------------------------------------------

def _expand(text: str) -> str:
    for pattern, repl in _SHORT:
        text = pattern.sub(repl, text)
    return text


def _words(name: str) -> tuple[str, ...]:
    return tuple(_expand(normalize(name)).split())


def _phrases(g: Game) -> list[tuple[tuple[str, ...], float, bool]]:
    """(words, weight, is_own_team). A whole name counts by its length, one telling word less."""
    out = []
    for names, own in (((g.name, *g.names), True), (g.opponent_names or (g.opponent,), False)):
        for n in names:
            w = tuple(t for t in _words(n) if t not in ("the",))
            if not w:
                continue
            # the whole name and every run of two or more of its words ("chicago fire" in "Chicago Fire FC")
            out += [(w[i:j], float(j - i), own) for i in range(len(w)) for j in range(i + 2, len(w) + 1)]
            if len(w) == 1:
                out.append((w, 1.0, own))
            out += [((t,), 0.9, own) for t in w if t not in NAME_STOP and len(t) >= 3 and not t.isdigit()]
    return out


def _word_score(said: str, word: str) -> float:
    if said == word:
        return 1.0
    if token_sim(said, word) >= 0.88:  # blue/blues
        return 0.9
    if min(len(said), len(word)) >= 6 and SequenceMatcher(None, said, word).ratio() >= 0.85:  # mainchester
        return 0.88
    stem = said.rstrip("s")
    if len(stem) >= 4 and word.startswith(stem) and len(word) > len(stem) + 1:  # cards -> cardinals
        return 0.85
    if len(said) >= 5 and word.endswith(said) and len(word) > len(said) + 2:  # hawks -> blackhawks
        return 0.85
    return 0.0


def _grams(g: Game) -> set[tuple[str, ...]]:
    """Every run of words in the team's own names: 'chicago' is in 'Chicago Cubs'."""
    out = set()
    for n in (g.name, *g.names):
        w = _words(n)
        out |= {w[i:j] for i in range(len(w)) for j in range(i + 1, len(w) + 1)}
    return out


def _find(said: list[str], games: list[Game]) -> tuple[list[str], set[int]]:
    """The followed teams the words name, and which words named them. Words that several teams share ("Chicago"
    for three Chicago teams) name all of them alike, however long they are."""
    grams = {g.key: _grams(g) for g in games}
    best: dict[str, tuple[float, set[int]]] = {}
    for g in games:
        top, where = 0.0, set()
        for phrase, weight, own in _phrases(g):
            if own and sum(phrase in gs for gs in grams.values()) > 1:
                weight = 0.9
            n = len(phrase)
            for i in range(len(said) - n + 1):
                if n == 1:
                    s = _word_score(said[i], phrase[0])
                    score = weight * s if s else 0.0
                else:
                    score = weight if tuple(said[i:i + n]) == phrase else 0.0
                score *= 1.0 if own else 0.7  # "the Avalanche game" is the Blues' game, but less surely
                if score > top:
                    top, where = score, set(range(i, i + n))
        if top:
            best[g.key] = (top, where)
    if not best:
        return [], set()
    high = max(s for s, _ in best.values())
    keys = [k for k, (s, _) in best.items() if s >= high - 1e-9]
    used = set().union(*(w for k, (s, w) in best.items() if k in keys))
    return keys, used


def ask(utterance: str, games: list[Game]) -> SportsQuery | None:
    """A question about the followed teams' games, or None. Commands ("play the blues") are never one."""
    text = _expand(normalize(utterance))
    said = text.split()
    if not said or said[0] in COMMAND_START or set(said) & NEWS:
        return None
    keys, used = _find(said, games)
    shape = re.sub(r"\b(?:TEAM )+", "TEAM ", " ".join("TEAM" if i in used else w for i, w in enumerate(said)) + " ")
    shape = shape.strip()
    teams = tuple(keys)
    gamey = bool(re.search(rf"\b(?:{_GAME_WORDS}|score|scores)\b", shape))  # a game is talked about
    if RESULT.search(shape) and (teams or gamey or re.search(r"\b(?:we|they) (?:win|lose|won|lost)\b", shape)):
        return SportsQuery("result", teams)
    if WINNING.search(shape) and (teams or gamey or re.fullmatch(r"who is (?:winning|ahead)(?: now| right now)?", shape)):
        return SportsQuery("winning", teams)
    if SCORE.search(shape) and (teams or re.fullmatch(
            r"(?:what is |whats |tell me )?(?:current |latest )?(?:score|scores)(?: now| right now)?|.*\b(?:game|match)\b.*",
            shape)):
        return SportsQuery("score", teams)
    if TODAY.search(shape) and ((teams and gamey) or (not teams and ANYONE.search(shape))):
        return SportsQuery("today", teams)
    if NEXT.search(shape) and (teams and gamey or re.search(r"\b(?:game|match|fixture|games|matches)\b", shape)):
        return SportsQuery("next", teams)
    if not teams and (m := UNKNOWN_TEAM.search(text)) and not set(m["x"].split()) & PEOPLE:
        return SportsQuery("next", (), named=m["x"].title())
    return None


# ---- saying it --------------------------------------------------------------------------------

def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def team(g: Game) -> str:
    """'the Blues', 'Manchester United': clubs are named bare, other teams with an article."""
    return _article(g.name, g.sport)


def opponent(g: Game) -> str:
    return _article(g.opponent or "their opponent", g.sport)


def _article(name: str, sport: str) -> str:
    if sport == "soccer" or name.lower().startswith("the ") or name == "their opponent":
        return name
    return f"the {name}"


def _local(start: datetime, now: datetime) -> datetime:
    if now.tzinfo is not None:
        return start.astimezone(now.tzinfo)
    return start.astimezone().replace(tzinfo=None)


def _clock(t: datetime) -> str:
    hour = t.hour % 12 or 12
    return f"{hour}{'' if t.minute == 0 else f':{t.minute:02d}'} {'AM' if t.hour < 12 else 'PM'}"


def when(start: datetime | None, now: datetime) -> str:
    """'tonight at 8 PM', 'tomorrow at 1:30 PM', 'on Saturday at 3 PM', 'on Friday, February 19 at 12:10 PM'."""
    if start is None:
        return ""
    t = _local(start, now)
    days, at = (t.date() - now.date()).days, _clock(t)
    if days <= 0:
        return f"tonight at {at}" if t.hour >= 17 else f"today at {at}"
    if days == 1:
        return f"tomorrow at {at}"
    if days < 7:
        return f"on {t:%A} at {at}"
    return f"on {t:%A, %B} {t.day} at {at}"


def ago(start: datetime | None, now: datetime) -> str:
    """'tonight', 'last night', 'yesterday', 'on Monday', 'on December 3'; '' when not known."""
    if start is None:
        return ""
    t = _local(start, now)
    days = (now.date() - t.date()).days
    if days <= 0:
        return "tonight" if t.hour >= 17 else "today"
    if days == 1:
        return "last night" if t.hour >= 17 else "yesterday"
    if days < 7:
        return f"on {t:%A}"
    return f"on {t:%B} {t.day}"


def stage(g: Game) -> str:
    """Where a game in play is: 'in the 2nd period', 'in the 67th minute', 'in the top of the 5th', 'at halftime'."""
    clock, p = (g.clock or "").strip(), g.period
    if re.search(r"\bhalf ?time\b|^ht$", clock, re.I):
        return "at halftime"
    if g.sport == "soccer" and (m := re.match(r"(\d+)'?\s*(\+\s*\d+)?", clock)):
        return "in stoppage time" if m[2] else f"in the {ordinal(int(m[1]))} minute"
    if g.sport == "baseball":
        if m := re.match(r"(top|bot|bottom|mid|middle|end)\w*\s+(?:of\s+)?(?:the\s+)?(\d+)", clock, re.I):
            part = {"top": "the top of", "bot": "the bottom of", "bottom": "the bottom of", "mid": "the middle of",
                    "middle": "the middle of", "end": "the end of"}[m[1].lower()]
            return f"{'at' if part.startswith('the end') else 'in'} {part} the {ordinal(int(m[2]))}"
        return f"in the {ordinal(p)} inning" if p else ""
    if not p:
        return ""
    regular = {"hockey": 3, "basketball": 4, "football": 4}.get(g.sport)
    if regular is None:
        return ""
    if p > regular:
        return "in overtime"
    return f"in the {ordinal(p)} {'period' if g.sport == 'hockey' else 'quarter'}"


def _scored(g: Game) -> bool:
    return g.team_score is not None and g.opponent_score is not None


def upcoming(g: Game, now: datetime) -> str:
    where = "" if g.home is None else ("at home " if g.home else "away ")
    return f"{team(g)} play {opponent(g)} {where}{when(g.start, now)}".strip()


def live(g: Game) -> str:
    """'the Blues lead the Avalanche 2 to 1 in the 2nd period'."""
    at = stage(g)
    if not _scored(g):
        return f"{team(g)} are playing {opponent(g)} right now{' ' + at if at else ''}"
    a, b = g.team_score, g.opponent_score
    if a == b:
        said = f"{team(g)} and {opponent(g)} are tied {a} to {b}"
    elif a > b:
        said = f"{team(g)} lead {opponent(g)} {a} to {b}"
    else:
        said = f"{opponent(g)} lead {team(g)} {b} to {a}"
    return f"{said} {at}".strip()


def winning(g: Game) -> str:
    at = stage(g)
    if not _scored(g):
        return live(g)
    a, b = g.team_score, g.opponent_score
    if a == b:
        said = f"nobody: {team(g)} and {opponent(g)} are tied {a} to {b}"
    elif a > b:
        said = f"{team(g)} are winning {a} to {b} against {opponent(g)}"
    else:
        said = f"{team(g)} are losing {b} to {a} to {opponent(g)}"
    return f"{said} {at}".strip()


def result(g: Game, now: datetime) -> str:
    """'the Blues beat the Avalanche 3 to 2 last night', 'Manchester United drew 1 to 1 with Sunderland'."""
    day = ago(g.start, now)
    a, b = g.team_score, g.opponent_score
    won = g.team_winner if g.team_winner is not None else (a > b if _scored(g) and a != b else None)
    lost = g.opponent_winner if g.opponent_winner is not None else (b > a if _scored(g) and a != b else None)
    hi, lo = (max(a, b), min(a, b)) if _scored(g) else (None, None)
    nums = f" {hi} to {lo}" if hi is not None else ""
    if won:
        said = f"{team(g)} beat {opponent(g)}{nums}"
    elif lost:
        said = f"{team(g)} lost{nums} to {opponent(g)}"
    elif _scored(g) and a == b:
        said = f"{team(g)} {'drew' if g.sport == 'soccer' else 'tied'}{nums} with {opponent(g)}"
    else:
        said = f"{team(g)} played {opponent(g)}"
    return f"{said} {day}".strip()


def answer(q: SportsQuery, games: list[Game], last_final: Callable[[str], Game | None], now: datetime,
           say: Callable[..., str]) -> str:
    """The spoken answer, in the personality's words around facts taken only from the sensors."""
    names = [g.name for g in games]
    if not games:
        return say("sports_off")
    if q.named and not q.teams:
        return say("sports_unknown", name=q.named, names=_join(names))
    chosen = [g for g in games if g.key in q.teams] or None
    if q.kind == "today":
        return _today(chosen, games, now, say)
    if chosen is None:
        return _any(q.kind, games, last_final, now, say)
    return " ".join(_one(q.kind, g, last_final, now, say) for g in chosen)


def _one(kind: str, g: Game, last_final, now: datetime, say) -> str:
    if g.state == LIVE:
        return say("sports_live", score=winning(g) if kind == "winning" else live(g))
    final = g if g.state == AFTER else last_final(g.key)
    nxt = say("sports_next", game=upcoming(g, now)) if g.state == BEFORE and g.start else \
        say("sports_no_game", team=team(g))
    if kind == "next":  # nothing scheduled yet, often right after a game: say how the last one went too
        scheduled = g.state == BEFORE and g.start
        return nxt if scheduled or not final else f"{nxt} {say('sports_result', result=result(final, now))}"
    if kind == "result":
        return say("sports_result", result=result(final, now)) if final else say("sports_no_result", team=g.name)
    parts = [say("sports_not_live", team=team(g))]  # "score" or "winning" with nothing on now
    if kind == "score" and final:
        parts.append(say("sports_result", result=result(final, now)))
    parts.append(nxt)
    return " ".join(parts)


def _any(kind: str, games: list[Game], last_final, now: datetime, say) -> str:
    """No team named: the games on now, or the soonest one, or the latest result."""
    on = [g for g in games if g.state == LIVE]
    if kind in ("score", "winning", "result") and on:
        return " ".join(say("sports_live", score=winning(g) if kind == "winning" else live(g)) for g in on)
    if kind == "result":
        finals = [f for g in games if (f := g if g.state == AFTER else last_final(g.key)) is not None]
        if not finals:
            return say("sports_no_result_any")
        latest = max(finals, key=lambda f: f.start.timestamp() if f.start else 0.0)
        return say("sports_result", result=result(latest, now))
    soon = sorted((g for g in games if g.state == BEFORE and g.start), key=lambda g: g.start)
    nxt = say("sports_next", game=upcoming(soon[0], now)) if soon else ""
    if kind == "next":
        return nxt or say("sports_none_scheduled")
    return " ".join(p for p in (say("sports_none_live"), nxt) if p)


def _today(chosen: list[Game] | None, games: list[Game], now: datetime, say) -> str:
    def today(g: Game) -> bool:
        return g.state == LIVE or (g.start is not None and g.state in (BEFORE, AFTER)
                                   and _local(g.start, now).date() == now.date())

    pool = chosen or games
    playing = [g for g in pool if today(g)]
    if playing:
        said = [live(g) if g.state == LIVE else result(g, now) if g.state == AFTER else upcoming(g, now)
                for g in sorted(playing, key=lambda g: g.start.timestamp() if g.start else 0.0)]
        return say("sports_today", games=_join(said))
    soon = sorted((g for g in pool if g.state == BEFORE and g.start), key=lambda g: g.start)
    first = say("sports_not_today", team=team(chosen[0])) if chosen and len(chosen) == 1 else say("sports_none_today")
    return " ".join([first] + ([say("sports_next", game=upcoming(soon[0], now))] if soon else []))


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]
