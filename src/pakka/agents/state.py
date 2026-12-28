"""What LangGraph remembers about one case. Saved in Postgres after every step."""

import operator
from typing import Annotated, Any, TypedDict


def merge(old: dict, new: dict) -> dict:
    return {**(old or {}), **(new or {})}


class CaseState(TypedDict, total=False):
    event: dict  # the event being handled now
    case: dict  # facts from the database, refreshed every turn (customer, appliance, current slot)

    awaiting: str  # what the customer was last asked
    ask: dict | None  # that question, so it can be repeated: {"key": .., "slots": ..} or {"goal": ..}
    speak: bool  # say `ask` at the end of this turn
    question: dict | None  # a question from the customer, for RAG
    farewell: str | None  # the last line, kept back until their question is answered
    other_menu: bool  # another menu was read out, so the opening keys no longer work

    choice: str | None  # keep, move, cancel, open, take, decline
    offer: dict | None  # the slot on the table right now
    wish: dict | None  # the last time the customer asked for
    declined: list  # slots they said no to on this call
    details: dict  # problem, landmark, preferred_time
    skipped: list  # details we stopped asking for
    statements: list  # everything they said that matters, with replaced ones marked

    wrong_keys: int
    unclear: int
    spoke: bool
    ended: bool
    human: dict | None  # why a person must decide, when they must
    by_human: dict | None  # what the person decided
    slot_lost: bool  # they said yes, but the slot could not be booked any more
    freed: str | None  # outbox key of a slot this case gave up
    opened: int | None  # the call attempt in which the opening was said
    location_asked: bool  # we asked for their location in WhatsApp
    result: str | None
    reason: str | None

    understanding: dict | None
    timings: Annotated[dict, merge]
    readings: Annotated[list[dict[str, Any]], operator.add]  # one per sentence: who read it, how sure, how fast
    transcript: Annotated[list[dict[str, Any]], operator.add]
    decisions: Annotated[list[dict[str, str]], operator.add]


FRESH: dict[str, Any] = {
    "awaiting": "nothing", "ask": None, "speak": False, "question": None, "choice": None, "offer": None, "wish": None,
    "declined": [], "details": {}, "skipped": [], "statements": [], "wrong_keys": 0, "unclear": 0, "spoke": False,
    "ended": False, "human": None, "by_human": None, "freed": None, "result": None, "reason": None, "understanding": None,
    "farewell": None, "other_menu": False, "slot_lost": False, "opened": None, "location_asked": False,
}  # fmt: skip
