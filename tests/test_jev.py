"""When Jev's labels are used, when Haiku is asked instead, and what happens when Jev is down. No network."""

import httpx
import pytest

from pakka.ai.jev import REVIEW, TURN, Answer, Jev, as_understanding
from pakka.contracts import MOOD, WHY, Heard, TurnContext


def ctx(awaiting="menu", lang="en") -> TurnContext:
    return TurnContext(lang=lang, awaiting=awaiting, question_asked="?", customer_name="A", appliance="ac", current_slot="none")


def labels(**found) -> dict[str, Answer]:
    """Everything "none" and sure, except what a test names: a label, or a probability."""
    base = {name: "none" if q["type"] == "choice" else 0.02 for name, q in TURN.items()} | found
    return {k: v if isinstance(v, Answer) else Answer(v, 0.97, {v: 0.97} if isinstance(v, str) else {}) for k, v in base.items()}


def read(text="haan aa jaiye", awaiting="menu", **found):
    return as_understanding(labels(**found), text, ctx(awaiting))


def test_plain_yes():
    u, sure = read(visit="confirm", answer="yes", commitment="firm")
    assert (u.visit_intent, u.answer, u.commitment, u.time) == ("confirm", "yes", "firm", None) and sure == 0.97


def test_danger_is_raised_even_when_not_sure():
    u, _ = read("the wire melted", danger=0.55, visit=Answer("confirm", 0.4))
    assert u.danger.quote == "the wire melted"


@pytest.mark.parametrize(
    "found",
    [
        {"danger": 0.4},  # not a clear no
        {"do_not_call": 0.5, "visit": "cancel"},
        {"detail": 0.9, "visit": "confirm"},  # needs a clean summary
        {"visit": Answer("cancel", 0.85)},
        {"visit": "confirm", "answer": Answer("yes", 0.6, {"yes": 0.6, "no": 0.4})},  # yes and no in one breath
        {"visit": "cancel", "day": Answer("tomorrow", 0.5, {"tomorrow": 0.5, "later": 0.5})},
        {"question": 0.95, "visit": "confirm"},  # two things in one breath
        {},  # nothing understood
    ],
)
def test_haiku_is_asked_when_in_doubt(found):
    assert read(**found) is None


def test_no_or_nothing_is_the_same_once_they_cancel():
    u, _ = read("cancel kar do", visit="cancel", commitment="firm", answer=Answer("no", 0.5, {"no": 0.5, "none": 0.48, "yes": 0.02}))
    assert (u.visit_intent, u.answer) == ("cancel", "none")


def test_time_comes_from_the_phrase_table():
    u, _ = read("4 ke baad aana", visit="change_time", commitment="firm", timing=0.95, day="none")
    assert u.time.windows == [16] and u.time.quote == "4 ke baad aana"
    assert read("jab suraj doobe", visit="change_time", commitment="firm", timing=0.95) is None  # not in the table


@pytest.mark.parametrize("visit", ["cannot_make_it", "confirm"])
def test_a_time_with_a_not_in_it_goes_to_haiku(visit):
    text = "I will not be home tomorrow in the morning"
    assert read(text, visit=visit, commitment="firm", timing=0.95, day="tomorrow") is None
    u, _ = read("kal ghar pe nahi hoon", visit="cannot_make_it", commitment="firm", timing=0.95, day="tomorrow")
    assert (u.time.day, u.time.windows) == ("tomorrow", [])


def test_a_time_word_that_is_not_about_the_visit():
    u, _ = read("haan confirm hai main lunch kar raha hoon", visit="confirm", answer="yes", commitment="firm")
    assert u.visit_intent == "confirm" and u.time is None


@pytest.mark.parametrize("text", ["haan kal 3:30 aa jaiye", "kal din mein aa jaiye", "yes tomorrow five"])
def test_a_time_the_table_cannot_read_goes_to_haiku(text):
    assert read(text, visit="confirm", answer="yes", commitment="firm", day="tomorrow", timing=0.97) is None


@pytest.mark.parametrize("awaiting", ["best_time", "take_slot"])
def test_having_lunch_does_not_undo_a_yes(awaiting):
    text, yes = "haan theek hai, main abhi lunch kar raha hoon", {"visit": "confirm", "answer": "yes", "commitment": "firm"}
    u, _ = read(text, awaiting, **yes)
    assert u.answer == "yes" and u.time is None
    assert read(text, awaiting, **yes, timing=0.5) is None  # maybe about the visit: Haiku reads it


def test_yes_together_with_a_question_goes_to_haiku():
    assert read("yes, and how much is it", "take_offer", question=0.95, answer="yes") is None
    assert read("how much is it", "take_offer", question=0.95)[0].question


def test_come_at_my_old_time_is_not_a_yes_to_the_new_one():
    assert read("please come at my old time", "take_slot", visit="confirm", commitment="firm") is None


def test_danger_keeps_a_do_not_call():
    u, _ = read("cord went brown, lose my number", danger=0.9, do_not_call=0.95)
    assert u.danger and u.do_not_call


def test_a_yes_to_an_either_or_question_is_not_a_confirmation():
    assert read(awaiting="change_or_cancel", visit="confirm", answer="yes", commitment="firm") is None


def test_label_names_match_the_contract():
    assert set(REVIEW["why"]["criteria"]) == set(WHY) - {"not_clear"} and set(REVIEW["mood"]["criteria"]) == set(MOOD) - {"not_clear"}


def jev(handler) -> Jev:
    j = Jev("key", "http://jev", "jev-test", 1)
    j._http = httpx.AsyncClient(base_url="http://jev", transport=httpx.MockTransport(handler))
    return j


async def test_no_key_no_call():
    assert await Jev("", "http://jev", "m", 1).ask("hi", {}) is None


async def test_no_credit_pauses_jev_and_is_logged(caplog):
    calls = []

    def refuse(request):
        calls.append(1)
        return httpx.Response(402)

    j = jev(refuse)
    assert await j.read_turn("haan", ctx()) is None and await j.read_turn("haan", ctx()) is None
    assert len(calls) == 1 and "credit" in caplog.text


@pytest.mark.parametrize("reply", [httpx.Response(500), httpx.Response(200, json={"answers": {}}), httpx.Response(200, text="oops")])
async def test_a_broken_reply_is_no_answer(reply):
    assert await jev(lambda _: reply).review([Heard(who="customer", text="hi")]) is None
