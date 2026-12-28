"""Jev, TypeSafe's decision model: answers closed questions about a text with a probability, in about 0.3 seconds.

It cannot write or copy words. So it reads the plain turns ("haan aa jaiye", "how much is the visit?"), and whatever
it is not sure of, or needs a clean summary, goes on to Haiku. Like every model here it only reads: code decides.
"""

import logging
import re
import time
from typing import NamedTuple

import httpx
from langsmith import traceable

from pakka.ai.phrases import names_a_time, time_windows
from pakka.contracts import Heard, Quoted, Review, SecondRead, TimeWish, TurnContext, Understanding

log = logging.getLogger(__name__)

# Checked with scripts/measure_jev.py: no wrong answer there reached these bars.
SURE = 0.9  # what to do with the visit
FAIRLY_SURE = 0.75  # tone, day, the FAQ entry, labels
YES = 0.85
IN_DOUBT = 0.35  # a yes/no question above this is not a clear no
DANGER = 0.5  # low on purpose: a false alarm costs one phone call
PAUSE_S = 900  # after "no credit" or "bad key", so that every turn does not wait for a refusal


class Answer(NamedTuple):
    value: str | float  # the chosen label, or the probability of yes
    sure: float
    odds: dict[str, float] | None = None  # of every label

    def rules_out(self, *labels: str) -> bool:
        return sum((self.odds or {}).get(label, 0) for label in labels) <= 1 - FAIRLY_SURE


def _pick(instructions: str, **options: str) -> dict:
    return {"type": "choice", "instructions": instructions, "criteria": options}


def _is_true(statement: str) -> dict:
    return {"type": "noul", "instructions": statement}


TURN = {
    "visit": _pick(
        "In this turn of a phone call about a booked home-repair visit tomorrow, what does the customer want done with the visit?",
        none="says nothing about whether or when the visit should happen, for example only describes the problem, "
        "the address, or asks a question",
        confirm="the visit is fine as booked, please come",
        cannot_make_it="will not be home or is not free, and does not ask to cancel",
        change_time="asks for another time, or says when to come",
        cancel="asks to cancel, or does not want the visit any more",
    ),
    "answer": _pick(
        "Does the customer's turn say yes or no to the question they were just asked?",
        none="neither",
        yes="agrees, or says yes",
        no="refuses, or says no",
    ),
    "commitment": _pick(
        "How sure does the customer sound about the visit?",
        none="says nothing about the visit",
        firm="a clear statement or request",
        soft="unsure: maybe, perhaps, shayad, dekhte hain, sometime",
    ),
    "day": _pick(
        "Which day does the customer name for the visit? The booked visit is tomorrow (kal).",
        none="names no day for the visit",
        tomorrow="tomorrow, kal",
        day_after="the day after tomorrow, parson",
        later="any later day",
    ),
    "timing": _is_true("The customer mentions a day, a clock time or a part of the day."),
    "question": _is_true("The customer asks for information, such as a price, a rule or how something works."),
    "detail": _is_true("The customer says what is wrong with an appliance, or describes where they live, or names a landmark."),
    "danger": _is_true(
        "The customer reports something at home that can cause fire, electric shock, a gas leak or injury: smoke, a burning smell, "
        "sparks, a shock or tingling, a melted or blackened wire or plug. False if the appliance only does not work, or they say there "
        "is no such sign."
    ),
    "do_not_call": _is_true(
        "The customer wants us to never phone them again. False if they only mean not now, not on one day, or call before coming."
    ),
}

REVIEW = {
    "why": _pick(
        "Why did the customer cancel, move or refuse the visit? Only what they said themselves.",
        not_said="kept the visit, or gave no reason",
        not_home="will not be home or is busy then",
        already_fixed="the appliance works again or was already repaired",
        too_costly="the price is too high",
        went_elsewhere="chose another repair company",
        other="another reason that they did say",
    ),
    "mood": _pick(
        "How did the customer sound over the whole call?",
        fine="calm, friendly or neutral",
        worried="worried or anxious",
        annoyed="annoyed, impatient or angry",
    ),
    "unsure": _is_true("By the end of the call the customer still sounds unsure whether they will be home for the visit."),
    "repeated": _is_true("The customer had to say the same thing again because the caller did not follow, or had to correct the caller."),
    "wants_person": _is_true("The customer asked to talk to a human."),
}

FINAL = _pick(
    "The call has ended. What does the customer finally want? Their last clear word counts, by key or by voice.",
    unclear="anything vague, unfinished or contradictory",
    keep="the visit stays at the booked time",
    move="they clearly accepted another time that was offered",
    cancel="they asked to cancel the visit",
    take="a waiting-list offer: they clearly accepted it",
    decline="a waiting-list offer: they said no",
)


class Jev:
    """Every method returns None when Jev is off, slow, failing or not sure. The caller then uses Haiku."""

    def __init__(self, key: str, url: str, model: str, timeout: float) -> None:
        self.on, self._model, self._timeout, self._paused_until = bool(key), model, timeout, 0.0
        self._http = httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {key}"})

    async def ask(self, text: str, questions: dict[str, dict], *, live: bool = True) -> dict[str, Answer] | None:
        if not self.on or time.monotonic() < self._paused_until:
            return None
        try:
            return await self._ask(text, questions, self._timeout if live else 6)
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (401, 402, 403):
                self._paused_until = time.monotonic() + PAUSE_S
                log.error("jev refused us (%s): check the key and the credit. Haiku reads every turn until then.", e.response.status_code)
            else:
                log.warning("jev failed: %s", e.response.status_code)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
            log.warning("jev failed: %s", type(e).__name__)
        return None

    @traceable(run_type="llm", name="Jev", process_inputs=lambda i: {"text": i["text"], "questions": i["questions"]})
    async def _ask(self, text: str, questions: dict[str, dict], timeout: float) -> dict[str, Answer]:
        body = {"model": self._model, "state": text, "questions": questions}
        reply = await self._http.post("/v1/systemone", json=body, timeout=timeout)
        reply.raise_for_status()
        answers, found = reply.json()["answers"], {}
        for name, question in questions.items():
            if question["type"] == "choice":
                label = answers[name]["choice"]
                if label not in question["criteria"]:
                    raise ValueError(name)
                odds = {k: float(p) for k, p in answers[name]["probabilities"].items()}
                found[name] = Answer(label, odds[label], odds)
            else:
                yes = float(answers[name]["noul"])
                found[name] = Answer(yes, max(yes, 1 - yes))
        return found

    # --- its four jobs ----------------------------------------------------------------------------------

    async def read_turn(self, text: str, ctx: TurnContext) -> tuple[Understanding, float] | None:
        """A plain turn, with how sure Jev is. None: Haiku should read it."""
        found = await self.ask(f"The customer was asked: {ctx.question_asked}\nThe customer said: {text}", TURN)
        return found and as_understanding(found, text, ctx)

    async def pick_faq(self, question: str, entries: dict[str, str]) -> str | None:
        """The id of the entry that answers the question, or "none"."""
        ask = _pick(
            "Which entry answers the customer's question? An entry that is only related is 'none'. "
            "The price of one named part does not answer what the customer's own repair will cost.",
            none="no entry answers it",
            **entries,
        )
        found = await self.ask(f"The customer asked: {question}", {"entry": ask}, live=False)
        return found["entry"].value if found and found["entry"].sure >= FAIRLY_SURE else None

    async def final_wish(self, transcript: list[Heard]) -> SecondRead | None:
        """What the whole call says, when Jev is sure of it."""
        found = await self.ask(_as_text(transcript), {"final": FINAL}, live=False)
        return SecondRead(outcome=found["final"].value, quote="") if found and found["final"].sure >= YES else None

    async def review(self, transcript: list[Heard]) -> Review | None:
        """None means "try again later". Without a key nobody reads the call, so a person may set the labels."""
        if not self.on:
            return Review(why="not_clear", mood="not_clear", unsure=0, repeated=0, wants_person=0)
        found = await self.ask(_as_text(transcript), REVIEW, live=False)
        if not found:
            return None
        labels = {f: found[f].value if found[f].sure >= FAIRLY_SURE else "not_clear" for f in ("why", "mood")}
        return Review(**labels, **{f: round(found[f].value, 2) for f in ("unsure", "repeated", "wants_person")})


def _as_text(transcript: list[Heard]) -> str:
    return "\n".join(f"{h.who}: {h.text}" for h in transcript)


def as_understanding(found: dict[str, Answer], text: str, ctx: TurnContext) -> tuple[Understanding, float] | None:
    """Jev's labels in Haiku's shape, but only when the turn is about one thing and every label that matters is sure.

    Jev cannot copy words, so where a quote is needed the quote is the whole turn.
    """
    fields: dict = dict.fromkeys(("appliance", "problem", "landmark", "time", "question", "danger", "do_not_call"))
    fields |= {"visit_intent": "none", "answer": "none", "commitment": "none"}
    fields["language"] = "hi" if re.search(r"[\u0900-\u097f]", text) else "hinglish" if ctx.lang == "hi" else ctx.lang
    visit, answer, commitment, day = (found[f] for f in ("visit", "answer", "commitment", "day"))
    danger, asks, detail, timing = (found[f].value for f in ("danger", "question", "detail", "timing"))

    if danger >= DANGER:
        fields["danger"] = Quoted(value="possible danger", quote=text)
        if found["do_not_call"].value >= YES:
            fields["do_not_call"] = Quoted(value="do not call", quote=text)
        return Understanding(**fields), danger
    if danger >= IN_DOUBT or detail >= IN_DOUBT or found["do_not_call"].value >= IN_DOUBT or visit.sure < SURE:
        return None

    only_asks = visit.value == commitment.value == "none" and answer.rules_out("yes", "no")
    if asks >= YES and only_asks and timing < IN_DOUBT:
        return Understanding(**fields | {"question": Quoted(value=text, quote=text)}), min(asks, visit.sure)
    # "No" or no answer at all is the same thing once they cancel. A "yes" would not be.
    against = {"none": (), "confirm": ("no",)}.get(visit.value, ("yes",))
    clear = answer.rules_out(*against) if against else answer.sure >= FAIRLY_SURE
    if asks >= IN_DOUBT or not clear or commitment.sure < FAIRLY_SURE:
        return None
    if visit.value == answer.value == commitment.value == "none":
        return None
    if visit.value == "confirm" and ctx.awaiting in ("change_or_cancel", "time", "after_cancel"):
        return None  # "yes" to "change it or cancel it?" says nothing yet
    said = answer.value if answer.sure >= FAIRLY_SURE else "none"
    if visit.value == "confirm" and ctx.awaiting == "take_slot" and said != "yes":
        return None  # "come at my old time" is not a yes to the new one

    # "Yes, I am having lunch" has a time word but no time for the visit, so the phrase table alone is not enough.
    just_yes = said == "yes" or visit.value == "confirm"
    about_time = visit.value == "change_time" or (ctx.awaiting in ("time", "best_time", "take_slot") and not just_yes)
    if about_time or timing >= IN_DOUBT or day.value != "none":
        windows = time_windows(text)
        named = day.value if day.sure >= FAIRLY_SURE and day.value != "none" else None
        if named is None and not day.rules_out("day_after", "later"):
            return None  # maybe another day
        if windows is None and (names_a_time(text) or visit.value == "change_time" or (timing >= IN_DOUBT and not named)):
            return None  # a time that the phrase table cannot read
        if windows is not None and not about_time and timing < YES:
            return None  # is the time about the visit?
        if named or windows is not None:
            fields["time"] = TimeWish(quote=text, day=named, windows=windows or [])
    fields |= {"visit_intent": visit.value, "answer": said, "commitment": commitment.value}
    return Understanding(**fields), min(visit.sure, commitment.sure) if against else min(visit.sure, answer.sure, commitment.sure)
