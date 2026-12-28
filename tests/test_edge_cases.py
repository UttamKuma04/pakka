"""Rare moments that once went wrong: old taps, late danger, takeovers of an offer, a call that Pakka ends itself."""

import asyncio
import sys

import pytest
from conftest import Caller
from pymongo import AsyncMongoClient

from pakka.agents import decision
from pakka.api import app
from pakka.contracts import Event, Review, SecondRead
from pakka.engine import DAY_CLOSED, WENT_SILENT, Refused
from pakka.store import board, read, records


def thread(view: dict, channel: str = "whatsapp") -> list[dict]:
    return view["phone"]["threads"][channel]


def lines(view: dict) -> list[str]:
    return [t["text"] for t in view["timeline"] if t["kind"] == "line"]


async def missed(engine, visit: str) -> tuple[Caller, dict]:
    c = Caller(engine, await engine.new_call(visit))
    return c, (await c.do("no_answer", "no answer"))["view"]


async def cancel(call, visit: str) -> Caller:
    c = await call(visit)
    await c.press("2")
    await c.hang_up()
    return c


async def offer_to(engine, sql, waiting: str) -> Caller:
    return Caller(engine, (await sql("SELECT case_id FROM offers WHERE waiting_id = %s AND result = 'asking'", waiting))[0]["case_id"])


async def task_of(sql, case_id: str, kind: str) -> dict:
    return (await sql("SELECT * FROM human_tasks WHERE case_id = %s AND kind = %s", case_id, kind))[0]


# --- messages delivered twice, late, or while the day is closing ------------------------------------------


async def test_an_old_tap_delivered_again_never_answers_a_newer_question(engine, monkeypatch):
    c, _ = await missed(engine, "V2")
    r = await c.write("speech", engine.brain.learn("I cannot make it", visit_intent="cannot_make_it", commitment="firm"))
    tap = Event(event_id="tap", type="key", value="1", channel="whatsapp", message_id=thread(r["view"])[-1]["id"])
    view = engine.view

    async def fails(_):
        raise ConnectionError

    monkeypatch.setattr(engine, "view", fails)  # the turn ran, but its answer was never saved
    with pytest.raises(ConnectionError):
        await engine.send(c.case_id, tap)
    monkeypatch.setattr(engine, "view", view)
    r = await c.write("speech", engine.brain.learn("4 pm", visit_intent="change_time", commitment="firm", windows=[16]))
    assert r["view"]["awaiting"] == "take_slot"
    again = await engine.send(c.case_id, tap)
    assert again["says"] == [] and again["view"]["choice"] == "open" and again["view"]["awaiting"] == "take_slot"


@pytest.mark.parametrize("channel", ["whatsapp", "call"])
async def test_danger_after_the_call_gets_the_safety_words(engine, call, sql, channel):
    c = await call("V2")
    await c.press("1")
    await c.hang_up()
    r = await (c.write("speech", "there is a burning smell") if channel == "whatsapp" else c.say("there is a burning smell"))
    assert "112" in r["says"][0]["text"] and "112" in thread(r["view"], "sms")[0]["text"]
    task = await task_of(sql, c.case_id, "danger")
    assert task["urgent"] and task["notes"] == []


async def test_a_message_that_says_stop(engine, call, sql):
    c = await call("V2")
    await c.press("1")
    await c.hang_up()
    r = await c.write("speech", "STOP")
    assert "message you again" in r["says"][0]["text"] and await sql("SELECT 1 FROM do_not_call")
    assert not await sql("SELECT 1 FROM human_tasks WHERE kind = 'late'")
    count = len(thread(r["view"]))
    r = await c.write("speech", "hello?")
    assert len(thread(r["view"])) == count + 1  # their words are kept, and we do not write back


async def test_an_answer_that_arrives_while_the_day_closes(engine, sql):
    c, view = await missed(engine, "V2")
    await sql("UPDATE day_status SET closed_at = now() WHERE label = 'tomorrow' RETURNING 1")
    r = await c.write("key", "1", thread(view)[-1]["id"])
    assert r["view"]["choice"] == "keep"
    await engine.close_day()
    assert (await engine.view(c.case_id))["result"] == "confirmed"


async def test_an_unanswered_second_ring_does_not_undo_a_whatsapp_answer(engine, sql):
    c, view = await missed(engine, "V2")
    await c.write("key", "1", thread(view)[-1]["id"])
    r = await c.do("no_answer", "no answer")
    assert r["view"]["status"] == "live" and r["view"]["channel"] == "whatsapp" and r["view"]["choice"] == "keep"
    assert [x["outcome"] for x in await sql("SELECT outcome FROM call_attempts ORDER BY attempt")] == ["no answer", "no answer"]
    view = (await c.hang_up())["view"]
    assert view["result"] == "confirmed" and view["disposition"]["line"] == "no_answer" and view["seconds"] is None


async def test_second_call_says_who_is_calling_even_after_a_tap(engine):
    c, view = await missed(engine, "V2")
    await c.write("key", "1", thread(view)[-1]["id"])
    r = await c.start()
    assert "automated call" in r["says"][0]["text"] and "Press 1" not in r["says"][0]["text"] and len(r["says"]) >= 2


async def test_a_hold_that_ran_out_is_still_theirs_when_nobody_took_it(engine, call, sql):
    c = await call("V1")
    await c.say(engine.brain.learn("after 4", visit_intent="change_time", commitment="firm", windows=[16]))
    await sql("DELETE FROM schedule WHERE state = 'held' RETURNING 1")
    r = await c.press("1")
    assert r["view"]["choice"] == "move" and len(await sql("SELECT 1 FROM schedule WHERE state = 'accepted'")) == 1


async def test_the_daily_limit_never_silences_a_customer_who_talks_to_a_person(engine, call, monkeypatch):
    monkeypatch.setattr(engine.settings, "daily_turn_cap", 0)
    c = await call("V1")
    words = Event(event_id="z", type="speech", value="I am at work, come after six")
    with pytest.raises(Refused, match="limit"):
        await engine.count_turn(c.case_id, words)
    await c.do("takeover")
    await engine.count_turn(c.case_id, words)


# --- the waiting list ---------------------------------------------------------------------------------------


async def test_a_slot_waits_for_somebody_who_is_busy_with_another_offer(engine, call, sql):
    await cancel(call, "V8")
    await cancel(call, "V9")
    await (await offer_to(engine, sql, "W1")).do("no_answer", "no answer")
    reasons = [r["open_reason"] for r in await sql("SELECT open_reason FROM technician_windows WHERE window_start = 16")]
    assert "Left open: waiting for Rohan Mehta's answer about another time" in reasons
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    await w4.press("2")
    asked = await sql("SELECT window_start, result FROM offers WHERE waiting_id = 'W4' ORDER BY window_start")
    assert [tuple(a.values()) for a in asked] == [(14, "declined"), (16, "asking")]


async def test_the_offered_slot_is_held_for_a_technician_who_can_do_it(engine, call, sql):
    await cancel(call, "V9")
    held = (await sql("SELECT technician_id, appliance FROM schedule WHERE state = 'held'"))[0]
    assert await sql("SELECT 1 FROM technician_skills WHERE technician_id = %s AND appliance = %s", *held.values())


async def test_taking_over_an_offer_keeps_the_slot_for_that_customer(engine, call, sql):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    await w4.do("takeover")
    assert len(await sql("SELECT 1 FROM offers")) == 1
    task = await task_of(sql, w4.case_id, "takeover")
    with pytest.raises(Refused):
        await engine.resolve(task["id"], "done")
    await engine.resolve(task["id"], "keep")
    view = await engine.view(w4.case_id)
    assert view["result"] == "filled" and "None" not in view["reason"] and "Agreed with our team" in view["reason"]


async def test_freeing_a_taken_over_offer_asks_the_next_person_once(engine, call, sql):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    await w4.do("takeover")
    await engine.resolve((await task_of(sql, w4.case_id, "takeover"))["id"], "free")
    assert (await engine.view(w4.case_id))["reason"] == "Not booked, decided by our team"
    assert [o["waiting_id"] for o in await sql("SELECT waiting_id FROM offers WHERE result = 'asking'")] == ["W1"]


async def test_danger_on_an_offer_passes_the_slot_on_only_once(engine, call, sql):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    await w4.say("there is a burning smell")
    await engine.resolve((await task_of(sql, w4.case_id, "danger"))["id"], "free")
    keys = [r["key"] for r in await sql("SELECT key FROM outbox WHERE kind = 'dispatch' ORDER BY id")]
    assert [k.split("#")[1] for k in keys] == ["0", "1"]


async def test_an_offer_nobody_called_before_the_day_closed(engine, call, sql):
    c = await cancel(call, "V8")
    report = await engine.close_day()
    assert "the day closed first" in (await engine.view(c.case_id))["next"][0]["text"]
    assert next(r for r in report["rows"] if r["id"] == "W4")["reason"] == "The day closed before they answered"
    offers = await sql("SELECT result FROM cases WHERE purpose = 'offer'")
    assert {o["result"] for o in offers} == {"day_closed"}  # not "declined": nobody asked them


async def test_an_offer_nobody_picked_up_is_not_a_no(engine, call, sql):
    await cancel(call, "V8")
    r = await (await offer_to(engine, sql, "W4")).do("no_answer", "no answer")
    assert r["view"]["result"] == "no_answer"


# --- a person takes over ------------------------------------------------------------------------------------


async def test_location_shared_with_a_person_reaches_the_technician(engine, call, sql):
    c = await call("V1")
    await c.press("1")
    await c.say(engine.brain.learn("not cooling", problem="not cooling"))
    r = await c.do("takeover")
    assert thread(r["view"])[0]["status"] == "sent"  # they can still share it
    r = await c.write("location", "Pin in Kothrud, Pune")
    assert r["view"]["details"]["landmark"] == "Pin in Kothrud, Pune" and r["says"] == []
    await engine.resolve((await task_of(sql, c.case_id, "takeover"))["id"], "keep")
    assert (await sql("SELECT landmark FROM visits WHERE id = 'V1'"))[0]["landmark"] == "Pin in Kothrud, Pune"


async def test_labels_read_what_was_said_to_the_person(engine, call, sql):
    heard = []

    async def review(transcript):
        heard.extend(t.text for t in transcript)
        return Review(why="too_costly", mood="annoyed", unsure=0.95, repeated=0.1, wants_person=0.95)

    engine.brain.review = review
    c = await call("V1")
    await c.do("takeover")
    await engine.review_calls()
    assert heard == []  # the call is still going on
    await engine.say(c.case_id, "p1", "This is Asha.")
    await c.say("it is too costly, cancel it")
    await engine.resolve((await task_of(sql, c.case_id, "takeover"))["id"], "free")
    await engine.review_calls()
    del engine.brain.review
    assert heard[-3:-1] == ["This is Asha.", "it is too costly, cancel it"]
    assert (await engine.view(c.case_id))["disposition"]["why"] == "too_costly"
    assert not await sql("SELECT 1 FROM human_tasks WHERE status = 'open'")  # a person has settled it already


async def test_an_old_label_never_lands_on_a_new_call(engine, call, sql):
    started, go_on = asyncio.Event(), asyncio.Event()

    async def slow(_):
        started.set()
        await go_on.wait()
        return Review(why="too_costly", mood="annoyed", unsure=0.1, repeated=0.1, wants_person=0.95)

    engine.brain.review = slow
    c = await call("V1")
    await c.say(engine.brain.learn("haan", answer="yes", commitment="firm"))
    await c.hang_up()
    reading = asyncio.create_task(engine.review_calls())
    await started.wait()
    await engine.reset()
    await call("V1")
    go_on.set()
    await reading
    del engine.brain.review
    assert not await sql("SELECT 1 FROM dispositions") and not await sql("SELECT 1 FROM human_tasks")


async def test_every_task_of_a_blocked_customer_warns(engine, call, sql):
    c = await call("V1")
    await c.do("takeover")
    await c.say("Do not call me again")
    view = (await c.hang_up())["view"]
    assert {t["kind"]: t["do_not_phone"] for t in view["tasks"]} == {"takeover": True, "do_not_call": True}


async def test_danger_during_a_takeover_sends_the_sms(engine, call):
    c = await call("V1")
    await c.do("takeover")
    r = await c.say("there is smoke now")
    assert r["says"] == [] and "112" in thread(r["view"], "sms")[0]["text"]


async def test_danger_again_after_it_was_settled_is_a_new_task(engine, call, sql):
    c = await call("V8")
    await c.say("burning smell aa rahi hai")
    task = await task_of(sql, c.case_id, "danger")
    await engine.resolve(task["id"], "keep", "told to unplug")
    await c.write("speech", "there is smoke now")
    again = await task_of(sql, c.case_id, "danger")
    assert (again["status"], again["resolution"], again["blocking"], again["notes"]) == ("open", None, False, ["there is smoke now"])
    assert again["created_at"] > task["created_at"]
    await engine.resolve(again["id"], "done")


# --- calls that Pakka ends itself -----------------------------------------------------------------------------


async def test_pakka_does_not_hang_up_on_a_person_or_on_somebody_talking(engine, call, sql):
    a, b = await call("V1"), await call("V2")
    await a.do("takeover")
    for c in (a, b):  # decided a moment ago, when both were silent
        await engine.send(c.case_id, Event(event_id=f"silent-{c.case_id}", type="hangup", value=WENT_SILENT), internal=True)
    assert (await engine.view(a.case_id))["with_person"] and (await engine.view(b.case_id))["status"] == "live"
    await engine.send(a.case_id, Event(event_id="close-a", type="hangup", value=DAY_CLOSED), internal=True)
    assert (await engine.view(a.case_id))["with_person"]
    await sql("UPDATE cases SET last_event_at = now() - interval '1 day' WHERE id = %s RETURNING 1", b.case_id)
    await engine.send(b.case_id, Event(event_id=f"silent-{b.case_id}", type="hangup", value=WENT_SILENT), internal=True)
    assert (await engine.view(b.case_id))["reason"] == "The line went silent before they chose"


async def test_closing_the_day_is_not_the_customer_hanging_up(engine, call):
    c = await call("V1")
    await engine.close_day()
    assert (await engine.view(c.case_id))["reason"] == "The day closed before they chose"


async def test_late_words_on_the_phone_are_in_the_timeline(engine, call):
    c = await call("V1")
    await c.press("1")
    await c.hang_up()
    r = await c.say("wait, please bring a ladder")
    assert lines(r["view"])[-2:] == ["wait, please bring a ladder", r["says"][0]["text"]]


# --- understanding ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("time", [{"day": "tomorrow"}, {"windows": [10]}, {"day": "tomorrow", "windows": [10, 12]}])
async def test_yes_come_tomorrow_is_a_yes(engine, call, time):
    c = await call("V1")  # booked tomorrow, 10 to 12
    r = await c.say(engine.brain.learn("haan kal aa jaiye", visit_intent="confirm", answer="yes", commitment="firm", **time))
    assert r["view"]["choice"] == "keep"


async def test_another_time_tomorrow_is_not_a_yes(engine, call):
    c = await call("V1")
    r = await c.say(engine.brain.learn("some other time tomorrow", visit_intent="change_time", commitment="firm", day="tomorrow"))
    assert r["view"]["awaiting"] == "take_slot" and r["view"]["offer"]["window"] != 10


async def test_come_at_my_old_time_does_not_take_the_new_one(engine, call):
    c = await call("V1")
    await c.say(engine.brain.learn("after 4", visit_intent="change_time", commitment="firm", windows=[16]))
    r = await c.say(engine.brain.learn("please come at my old time", visit_intent="confirm", commitment="firm"))
    assert r["view"]["choice"] != "move" and "definite" in r["says"][-1]["text"].replace("pakka hai", "definite")
    r = await c.say(engine.brain.learn("no, come as booked", visit_intent="confirm", answer="no", commitment="firm"))
    assert r["view"]["choice"] == "keep"


async def test_danger_and_do_not_call_from_a_model(engine, call, sql):
    c = await call("V1")
    text = engine.brain.learn("the cord went brown, lose my number", danger="cord went brown", do_not_call="lose my number")
    await c.say(text)
    assert await sql("SELECT 1 FROM do_not_call") and (await task_of(sql, c.case_id, "danger"))["do_not_phone"]


# --- the API ------------------------------------------------------------------------------------------------------


@pytest.fixture
async def web(engine):
    import httpx

    app.state.engine = engine
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        yield client


async def test_too_much_text_is_refused_in_plain_words(web, call):
    c = await call("V1")
    r = await web.post(f"/api/cases/{c.case_id}/say", json={"event_id": "x", "text": "a" * 301})
    assert r.status_code == 422 and r.json() == {"error": "That text is too long."}


async def test_a_long_story_is_heard(web, call, sql):
    c = await call("V1")
    story = "machine se gas leak ho rahi hai " * 40
    r = await web.post(f"/api/cases/{c.case_id}/events", json={"event_id": "long", "type": "speech", "value": story})
    assert r.status_code == 200 and (await task_of(sql, c.case_id, "danger"))["urgent"]


async def test_the_page_about_data_works_without_mongodb(web, engine):
    working, dead = engine.mongo, AsyncMongoClient("mongodb://127.0.0.1:1", serverSelectionTimeoutMS=100)
    engine.mongo = dead["x"]
    try:
        r = (await web.get("/api/data")).json()
    finally:
        engine.mongo = working
        await dead.close()
    assert r["mongo_down"] and r["schedule_rows"] and r["faq"] is not None


async def test_a_live_call_gets_one_voice(web, engine, call, sql, monkeypatch):
    from pakka import api

    monkeypatch.setattr(
        api,
        "get_settings",
        lambda: engine.settings.model_copy(
            update={"livekit_url": "wss://x", "livekit_api_key": "k", "livekit_api_secret": "s" * 32, "api_key": ""}
        ),
    )
    case = await engine.new_call("V1")
    first, second = [(await web.post(f"/api/cases/{case}/voice")).json()["room"] for _ in range(2)]  # nobody is talking yet
    await engine.send(case, Event(event_id="a", type="start", room=first))
    r = await web.post(f"/api/cases/{case}/voice")
    assert r.status_code == 409 and "already has a voice" in r.json()["error"]
    with pytest.raises(Refused, match="already has a voice"):
        await engine.send(case, Event(event_id="b", type="start", room=second))
    assert (await sql("SELECT room FROM cases WHERE id = %s", case))[0]["room"] == first


async def test_an_expired_hold_is_free_in_both_schedules(engine, call, sql):
    await cancel(call, "V8")
    await sql("UPDATE schedule SET expires_at = now() - interval '1 minute' WHERE state = 'held' RETURNING 1")
    async with engine.pool.connection() as conn:
        rows = await sql((read.ROOT / "queries" / "schedule.sql").read_text().replace("%", "%%").rstrip().rstrip(";"))
        board = await read.board_view(conn, False)
    assert not [r for r in rows if r["visit_status"] == "being offered"]
    cells = [c for t in board["technicians"] for c in t["cells"]["tomorrow"] if c["state"] == "open"]
    assert cells and all(c["reason"] for c in cells)


# --- a person took over -----------------------------------------------------------------------------------


async def ask_for(c, engine, text: str, window: int, day: str = "tomorrow") -> dict:
    return await c.say(engine.brain.learn(text, visit_intent="change_time", commitment="firm", windows=[window], day=day))


async def test_a_person_can_give_the_time_that_was_just_offered(engine, call, sql):
    c = await call("V1")
    await ask_for(c, engine, "after 4", 16)
    view = (await c.do("takeover"))["view"]
    assert view["tasks"][0]["held"] == {"day": "tomorrow", "window": 16}
    await engine.resolve(view["tasks"][0]["id"], "move", day="tomorrow", window=16)
    assert (await engine.view(c.case_id))["result"] == "moved"
    assert not await sql("SELECT 1 FROM schedule WHERE case_id = %s AND state <> 'booked'", c.case_id)


async def test_a_move_leaves_no_other_slot_on_hold(engine, call, sql):
    c = await call("V1")
    await ask_for(c, engine, "4 pm", 16)
    await c.press("1")
    await ask_for(c, engine, "day after at 12", 12, "day_after")
    await c.do("takeover")
    await engine.resolve((await task_of(sql, c.case_id, "takeover"))["id"], "move", day="tomorrow", window=16)
    assert not await sql("SELECT 1 FROM schedule WHERE case_id = %s AND state <> 'booked'", c.case_id)


async def test_the_place_can_be_shared_until_the_person_is_done(engine, call, sql):
    c = await call("V1")
    await c.press("1")
    await c.say(engine.brain.learn("not cooling", problem="not cooling"))
    await c.say(engine.brain.learn("near the temple", landmark="near the temple"))
    d = await call("V2")
    await d.press("1")
    await d.say("not cooling")
    await d.do("takeover")
    r = await d.say("okay, where do I share it")
    assert r["view"]["with_person"] and thread(r["view"])[0]["status"] == "sent"
    await engine.resolve((await task_of(sql, d.case_id, "takeover"))["id"], "keep")
    assert thread(await engine.view(d.case_id))[0]["status"] == "replaced"
    await c.do("takeover")
    r = await c.write("location", "Pin in Kothrud, Pune")  # newer than the words, so it wins
    assert r["view"]["details"]["landmark"] == "Pin in Kothrud, Pune"
    await engine.resolve((await task_of(sql, c.case_id, "takeover"))["id"], "keep")
    assert (await sql("SELECT landmark FROM visits WHERE id = 'V1'"))[0]["landmark"] == "Pin in Kothrud, Pune"


async def test_labels_and_a_decision_can_be_saved_at_the_same_time(engine, call, sql, monkeypatch):
    c = await call("V1")
    await c.say("hmm")
    await c.hang_up()
    inside, real = asyncio.Event(), decision.board.drop_unbooked

    async def slow(conn, case_id):
        inside.set()
        await asyncio.sleep(0.3)
        return await real(conn, case_id)

    monkeypatch.setattr(decision.board, "drop_unbooked", slow)
    task = (await sql("SELECT id FROM human_tasks WHERE blocking"))[0]["id"]
    decided = asyncio.create_task(engine.resolve(task, "keep"))
    await inside.wait()
    await asyncio.wait_for(asyncio.gather(engine.review_calls(), decided), 10)
    assert await sql("SELECT 1 FROM dispositions WHERE case_id = %s", c.case_id)


@pytest.mark.parametrize("finished", [False, True])
async def test_words_that_nobody_acted_on_are_heard_when_delivered_again(engine, call, sql, monkeypatch, finished):
    c = await call("V2")
    await c.press("1")
    if finished:
        await c.hang_up()
    step = "_late" if finished else "_facts"
    real = getattr(engine, step)

    async def fails(*_):
        raise ConnectionError

    monkeypatch.setattr(engine, step, fails)  # saved, but we stopped before doing anything with it
    lost = Event(
        event_id="lost",
        type="speech",
        channel="whatsapp",
        value=engine.brain.learn("not home, cancel", visit_intent="cancel", commitment="firm"),
    )
    with pytest.raises(ConnectionError):
        await engine.send(c.case_id, lost)
    monkeypatch.setattr(engine, step, real)
    await c.write("speech", "hello?")
    r = await engine.send(c.case_id, lost)
    if finished:
        tasks = str(await sql("SELECT quote, notes FROM human_tasks WHERE case_id = %s", c.case_id))
        assert r["says"] and tasks.count("not home, cancel") == 1
    else:
        assert r["view"]["choice"] == "cancel"


@pytest.mark.parametrize("why, reason", [("line went silent", "The line went silent"), ("call too long", "time limit"), ("", "Hung up")])
async def test_the_reason_says_who_ended_the_call(call, why, reason):
    c = await call("V1")
    assert reason in (await c.do("hangup", why))["view"]["reason"]


# --- the waiting list -------------------------------------------------------------------------------------


async def open_reasons(engine, window: int) -> list[str]:
    async with engine.pool.connection() as conn:
        board = await read.board_view(conn, False)
    return [c["reason"] for t in board["technicians"] for c in t["cells"]["tomorrow"] if c["window"] == window and c["state"] == "open"]


async def test_nobody_is_asked_twice_about_the_same_time(engine, call, sql):
    await cancel(call, "V10")
    await cancel(call, "V9")
    for who in ("W4", "W1"):
        w = await offer_to(engine, sql, who)
        await w.start()
        await w.press("2")
    asked = await sql("SELECT waiting_id, day, window_start, count(*) AS n FROM offers GROUP BY 1, 2, 3")
    assert asked and all(a["n"] == 1 for a in asked)


async def test_the_reason_of_an_open_slot_stays_true(engine, call, sql):
    await cancel(call, "V8")
    await sql("UPDATE schedule SET expires_at = now() - interval '1 minute' WHERE state = 'held' RETURNING 1")
    assert "is being asked about this time" in " ".join(await open_reasons(engine, 14))
    rows = await sql((read.ROOT / "queries" / "schedule.sql").read_text().replace("%", "%%").rstrip().rstrip(";"))
    assert any("is being asked about this time" in r["reason"] for r in rows)
    await cancel(call, "V9")
    await (await offer_to(engine, sql, "W1")).do("no_answer", "no answer")
    for key in ("2", "1"):
        w = await offer_to(engine, sql, "W4")
        await w.start()
        await w.press(key)
        await w.hang_up()
    assert "waiting for" not in " ".join(await open_reasons(engine, 16))


async def test_a_yes_counts_after_technicians_swapped(engine, call, sql):
    await cancel(call, "V7")
    await cancel(call, "V8")
    w1, w4 = await offer_to(engine, sql, "W1"), await offer_to(engine, sql, "W4")
    await w1.start()
    await w4.start()
    await w4.press("1")
    await w4.hang_up()
    r = await w1.press("1")
    slot = (await sql("SELECT technician_id FROM schedule WHERE case_id = %s AND state = 'accepted'", w1.case_id))[0]
    assert r["view"]["choice"] == "take" and r["view"]["offer"]["technician"] == slot["technician_id"]


async def test_a_no_while_a_slot_is_being_offered_is_not_missed(engine, call, sql, monkeypatch):
    await cancel(call, "V8")
    await cancel(call, "V9")
    w1, w4 = await offer_to(engine, sql, "W1"), await offer_to(engine, sql, "W4")
    await w4.start()
    real, offering, go = records._offer_slot, asyncio.Event(), asyncio.Event()

    async def slow(conn, mongo, row):
        await real(conn, mongo, row)
        if row["payload"]["window"] == 16 and not offering.is_set():
            offering.set()
            await go.wait()

    monkeypatch.setattr(records, "_offer_slot", slow)
    missed_call = asyncio.create_task(w1.do("no_answer", "no answer"))
    await offering.wait()
    no = asyncio.create_task(w4.press("2"))
    await asyncio.sleep(0.5)
    go.set()
    await asyncio.wait_for(asyncio.gather(missed_call, no), 10)
    await records.work_outbox(engine.pool, engine.mongo)
    assert await sql("SELECT 1 FROM offers WHERE waiting_id = 'W4' AND window_start = 16")


async def test_a_slot_is_passed_on_once_after_a_crash(engine, call, sql, monkeypatch):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    real = decision.hand_over

    async def dies(*given):
        await real(*given)
        raise ConnectionError

    monkeypatch.setattr(decision, "hand_over", dies)
    with pytest.raises(ConnectionError):
        await w4.say("there is a burning smell")
    monkeypatch.setattr(decision, "hand_over", real)
    await records.work_outbox(engine.pool, engine.mongo)
    await engine.resolve((await task_of(sql, w4.case_id, "danger"))["id"], "free")
    assert len(await sql("SELECT 1 FROM outbox WHERE kind = 'dispatch'")) == 2


# --- a time that we do not visit at -----------------------------------------------------------------------


async def test_a_yes_for_eight_at_night_does_not_confirm_the_morning(engine, call):
    c = await call("V1")
    text = engine.brain.learn("haan kal raat 8 baje aa jaiye", visit_intent="confirm", answer="yes", commitment="firm", day="tomorrow")
    r = await c.say(text)
    assert r["view"]["choice"] == "open" and r["view"]["awaiting"] == "take_slot"
    assert (r["view"]["offer"]["day"], r["view"]["offer"]["window"]) != ("tomorrow", 10)


# --- a slot that a call is still holding, and yeses that are not a plain yes ----------------------------------


def wants(engine, text: str, window: int, **labels) -> str:
    labels = {"visit_intent": "change_time", "commitment": "firm"} | labels
    return engine.brain.learn(text, windows=[window], day="tomorrow", **labels)


async def test_a_slot_held_by_a_call_is_offered_when_that_call_ends(engine, call, sql):
    await cancel(call, "V8")
    await cancel(call, "V9")
    await (await offer_to(engine, sql, "W1")).do("no_answer", "no answer")  # 4 to 6 now waits for W4, who is asked about 2 to 4
    v2 = await call("V2")
    await v2.press("3")
    await v2.say(wants(engine, "4 pm", 16))  # and this caller holds it
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    await w4.press("2")
    reasons = [r["open_reason"] for r in await sql("SELECT open_reason FROM technician_windows WHERE window_start = 16")]
    assert "Left open: a call about this time is not over yet" in reasons
    await v2.press("2")
    await v2.hang_up()
    assert await sql("SELECT 1 FROM offers WHERE waiting_id = 'W4' AND window_start = 16")


async def test_a_blocked_customer_does_not_keep_the_next_slot_waiting(engine, call, sql):
    await cancel(call, "V8")
    first = await offer_to(engine, sql, "W4")
    await first.start()
    await first.press("2")
    await (await offer_to(engine, sql, "W1")).do("no_answer", "no answer")
    await cancel(call, "V9")
    second = await offer_to(engine, sql, "W4")
    await first.write("speech", "please do not call me again")
    await engine.end_blocked_offers()
    ended = (await sql("SELECT result, reason FROM cases WHERE id = %s", second.case_id))[0]
    assert tuple(ended.values()) == ("do_not_call", "Asked us not to call")
    assert not await sql("SELECT 1 FROM call_attempts WHERE case_id = %s", second.case_id)
    assert await sql("SELECT 1 FROM offers WHERE waiting_id = 'W1' AND window_start = 16")
    steps = [t["text"] for t in (await engine.view(second.case_id))["timeline"] if t["kind"] == "step"]
    assert any(t.startswith("Not called") for t in steps) and not any(t.startswith("Attempt") for t in steps)


async def test_a_call_in_progress_is_not_ended_as_blocked(engine, call, sql):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    await engine.send(w4.case_id, Event(event_id="b", type="no_answer", value=decision.BLOCKED), internal=True)
    assert (await engine.view(w4.case_id))["status"] == "live"


async def test_a_slot_that_went_is_not_read_out(engine, call, sql):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await sql("UPDATE schedule SET expires_at = now() - interval '1 minute' WHERE state = 'held' RETURNING 1")
    v2 = await call("V2")
    await v2.press("3")
    await v2.say(wants(engine, "2 pm", 14))
    await v2.press("1")
    r = await w4.start()
    assert r["ended"] and "just taken" in " ".join(s["text"] for s in r["says"])
    assert r["view"]["result"] == "slot_gone"
    assert (await sql("SELECT status FROM waiting_list WHERE id = 'W4'"))[0]["status"] == "waiting"


async def test_an_old_offer_that_is_still_free_is_held_again(engine, call, sql):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await sql("DELETE FROM schedule WHERE state = 'held' RETURNING 1")
    r = await w4.start()
    assert not r["ended"] and await sql("SELECT 1 FROM schedule WHERE state = 'held' AND case_id = %s", w4.case_id)


async def test_a_missed_ring_does_not_undo_a_yes_to_an_offer(engine, call, sql):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    await w4.press("1")
    assert (await w4.do("no_answer", "no answer"))["view"]["result"] == "filled"


def slow_fill(monkeypatch) -> asyncio.Event:
    """Stop inside `fill`, after it has read the window and before it writes it again."""
    real, inside = board._technicians, asyncio.Event()

    async def slow(conn, day, window):
        if sys._getframe(1).f_code.co_name == "fill" and not inside.is_set():
            inside.set()
            await asyncio.sleep(0.4)
        return await real(conn, day, window)

    monkeypatch.setattr(board, "_technicians", slow)
    return inside


async def test_a_yes_during_another_booking_is_kept(engine, call, sql, monkeypatch):
    await cancel(call, "V6")
    await cancel(call, "V7")
    w1 = await offer_to(engine, sql, "W1")
    await w1.start()
    await w1.press("1")
    v3 = await call("V3")
    await v3.press("3")
    assert (await v3.say(wants(engine, "2 pm", 14)))["view"]["offer"]["window"] == 14
    inside = slow_fill(monkeypatch)
    booking = asyncio.create_task(w1.hang_up())
    await inside.wait()
    await v3.press("1")
    assert (await booking)["view"]["result"] == "filled"
    engine.brain.expect = "move"
    assert (await v3.hang_up())["view"]["result"] == "moved"


async def test_asking_for_another_time_during_a_booking_does_not_deadlock(engine, call, sql, monkeypatch):
    engine.brain.expect = "move"
    v6 = await call("V6")
    await v6.press("3")
    await v6.say(wants(engine, "4 pm", 16))
    await v6.press("1")
    await v6.hang_up()
    await cancel(call, "V7")
    await cancel(call, "V8")
    await (await offer_to(engine, sql, "W4")).do("no_answer", "no answer")
    w1 = await offer_to(engine, sql, "W1")
    await w1.start()
    await w1.press("1")
    v3 = await call("V3")
    await v3.press("3")
    await v3.say(wants(engine, "2 pm", 14))
    inside = slow_fill(monkeypatch)
    booking = asyncio.create_task(w1.hang_up())
    await inside.wait()
    await asyncio.gather(booking, v3.say(wants(engine, "4 pm", 16)))


async def test_closing_the_day_keeps_the_time_a_person_is_talking_about(engine, call, sql):
    v2 = await call("V2")
    await v2.hang_up()
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    await w4.do("takeover")
    await engine.close_day()
    tasks = {r["case_id"]: r["id"] for r in await sql("SELECT id, case_id FROM human_tasks WHERE blocking")}
    with pytest.raises(Refused):
        await engine.resolve(tasks["call-V2"], "move", day="tomorrow", window=14)
    await engine.resolve(tasks[w4.case_id], "keep")
    assert (await engine.view(w4.case_id))["result"] == "filled"


async def test_who_was_told_just_taken_is_asked_again_when_it_is_free(engine, call, sql):
    await cancel(call, "V8")
    first = await offer_to(engine, sql, "W4")
    await sql("UPDATE schedule SET expires_at = now() - interval '1 minute' WHERE state = 'held' RETURNING 1")
    v2 = await call("V2")
    await v2.press("3")
    await v2.say(wants(engine, "2 pm", 14))  # only looking at it
    told = (await first.start())["view"]
    assert told["result"] == "slot_gone" and not told["statements"]  # they never said a word
    await v2.press("2")  # keeps the old time after all
    await v2.hang_up()
    again = await offer_to(engine, sql, "W4")
    assert again.case_id != first.case_id
    await again.start()
    await again.press("1")
    assert (await again.hang_up())["view"]["result"] == "filled"


async def test_two_bookings_that_end_together_both_count(engine, call, sql, monkeypatch):
    await cancel(call, "V6")
    await cancel(call, "V7")
    w1 = await offer_to(engine, sql, "W1")
    await w1.start()
    await w1.press("1")
    v3 = await call("V3")
    await v3.press("3")
    await v3.say(wants(engine, "2 pm", 14))
    await v3.press("1")

    async def agree(transcript, ctx, choice):
        return SecondRead(outcome=choice, quote="")

    real, inside = records.lock_offers, asyncio.Event()

    async def slow(conn):
        await real(conn)
        if not inside.is_set():
            inside.set()
            await asyncio.sleep(0.3)

    monkeypatch.setattr(engine.brain, "read_again", agree)
    monkeypatch.setattr(records, "lock_offers", slow)
    first = asyncio.create_task(w1.hang_up())
    await inside.wait()
    ends = await asyncio.gather(first, v3.hang_up())
    assert [r["view"]["result"] for r in ends] == ["filled", "moved"]


async def test_yes_but_at_another_time_is_not_a_yes_to_the_offer(engine, call, sql):
    await cancel(call, "V8")
    w4 = await offer_to(engine, sql, "W4")
    await w4.start()
    r = await w4.say(wants(engine, "Haan chahiye, lekin subah aaiye", 10, answer="yes"))
    assert r["view"]["choice"] is None and r["view"]["awaiting"] == "take_offer"


async def test_a_plain_no_to_the_booked_time_asks_what_they_want(engine):
    c, _ = await missed(engine, "V1")
    r = await c.write("speech", engine.brain.learn("No", answer="no"))
    assert r["view"]["awaiting"] == "change_or_cancel"


async def test_no_keys_are_named_where_no_key_answers(engine, call):
    c = await call("V3")
    await c.press("1")
    engine.brain.down = True
    said = " ".join(s["text"] for s in (await c.say("it makes a noise"))["says"])
    assert "keys" not in said and "What is the problem" in said


@pytest.mark.parametrize("spoken_first", [True, False])
async def test_a_slow_model_sends_signs_of_life(monkeypatch, spoken_first):
    """The voice gives up after 8 silent seconds, so a long second reading must not look like a broken line."""
    import httpx

    from pakka import api

    class Slow:
        async def count_turn(self, *_):
            pass

        async def handle(self, *_):
            if spoken_first:
                yield {"say": {"text": "Goodbye."}}
            await asyncio.sleep(0.2)
            yield {"done": {"ended": True}}

    monkeypatch.setattr(api, "STILL_HERE_S", 0.05)
    monkeypatch.setattr(app.state, "engine", Slow(), raising=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        event = {"event_id": "slow", "type": "hangup"}
        reply = await client.post("/api/cases/x/events", json=event, headers={"accept": "application/x-ndjson"})
    got = reply.text.split("\n")
    assert (got[0].startswith('{"say"') if spoken_first else got[0] == "") and got[-2].startswith('{"done"') and got.count("") >= 3
