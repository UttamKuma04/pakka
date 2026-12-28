"""One conversation on many channels: WhatsApp beside a call, after a missed call, and a person who takes over."""

import asyncio

import pytest
from conftest import Caller

from pakka.contracts import Event, Review
from pakka.engine import Refused
from pakka.store import read


def thread(view: dict, channel: str = "whatsapp") -> list[dict]:
    return view["phone"]["threads"][channel]


def open_message(view: dict) -> dict:
    return next(m for m in reversed(thread(view)) if m["status"] == "sent")


async def missed(engine, visit: str) -> tuple[Caller, dict]:
    c = Caller(engine, await engine.new_call(visit))
    return c, (await c.do("no_answer", "no answer"))["view"]


async def test_location_shared_in_the_middle_of_a_call(engine, call, sql):
    c = await call("V1")
    await c.press("1")
    r = await c.say(engine.brain.learn("not cooling", problem="not cooling"))
    assert r["view"]["awaiting"] == "landmark" and open_message(r["view"])["wants"] == "location"
    r = await c.write("location", r["view"]["phone"]["home"], open_message(r["view"])["id"])
    assert r["view"]["details"]["landmark"] == "Pin in Kothrud, Pune" and r["view"]["awaiting"] == "best_time"
    assert "location" in r["says"][0]["text"] and r["view"]["channel"] == "call"  # said on the phone, not written
    assert thread(r["view"])[0]["answered"] == "location"
    assert (await c.press("1"))["view"]["result"] == "confirmed"
    assert (await sql("SELECT landmark FROM visits WHERE id = 'V1'"))[0]["landmark"] == "Pin in Kothrud, Pune"


async def test_location_request_ends_when_they_say_a_landmark(engine, call):
    c = await call("V1")
    await c.press("1")
    await c.say(engine.brain.learn("not cooling", problem="not cooling"))
    r = await c.say(engine.brain.learn("next to the temple", landmark="next to the temple"))
    assert thread(r["view"])[0]["status"] == "replaced"


async def test_location_before_it_was_asked_repeats_the_open_question(engine, call):
    c = await call("V1")
    r = await c.write("location", "Pin in Kothrud, Pune")
    assert r["view"]["awaiting"] == "menu" and "Press 1" in r["says"][-1]["text"].replace("1 dabaiye", "Press 1")


async def test_missed_call_goes_on_in_whatsapp_with_the_same_rules(engine, sql):
    c, view = await missed(engine, "V2")
    first = open_message(view)
    assert view["status"] == "retry" and [b["value"] for b in first["buttons"]] == ["1", "2", "3"]
    r = await c.write("key", "3", first["id"])
    assert r["view"]["channel"] == "whatsapp" and r["view"]["status"] == "live" and r["view"]["attempt"] == 1
    r = await c.write("speech", engine.brain.learn("after 4", visit_intent="change_time", commitment="firm", windows=[16]))
    offer = open_message(r["view"])
    assert "Press" not in offer["text"] and [b["value"] for b in offer["buttons"]] == ["1", "2", "3"]
    r = await c.write("key", "1", offer["id"])
    r = await c.write("speech", engine.brain.learn("it leaks", problem="it leaks"))
    engine.brain.expect = "move"
    r = await c.write("speech", engine.brain.learn("blue gate", landmark="blue gate"))
    assert r["view"]["result"] == "moved" and r["view"]["slot_before"]["window"] == 10 and r["view"]["slot_now"]["window"] == 16
    assert not await sql("SELECT 1 FROM call_attempts WHERE attempt = 2")


async def test_a_button_counts_once(engine):
    c, view = await missed(engine, "V2")
    tap = [Event(event_id=f"tap-{n}", type="key", value="1", channel="whatsapp", message_id=open_message(view)["id"]) for n in range(2)]
    done = await asyncio.gather(*(engine.send(c.case_id, t) for t in tap), return_exceptions=True)
    assert sum(isinstance(d, Refused) for d in done) == 1
    again = await engine.send(c.case_id, tap[0 if isinstance(done[1], Refused) else 1])  # the same tap delivered twice
    assert len(thread(again["view"])) == 3  # the question, the tap, one reply


async def test_an_old_or_foreign_button_does_nothing(engine):
    c, view = await missed(engine, "V2")
    old = open_message(view)["id"]
    await c.start()  # the second call is answered, so the message no longer counts
    with pytest.raises(Refused):
        await c.write("key", "2", old)
    other, _ = await missed(engine, "V3")
    with pytest.raises(Refused):
        await other.write("key", "2", old)
    assert (await engine.view(c.case_id))["choice"] is None


async def test_second_call_opens_properly_after_a_message(engine):
    c, _ = await missed(engine, "V2")
    r = await c.start()
    assert "automated call" in r["says"][0]["text"] and r["view"]["attempt"] == 2


async def test_danger_typed_in_whatsapp(engine, sql):
    c, _ = await missed(engine, "V2")
    r = await c.write("speech", "there is a burning smell")
    assert r["view"]["status"] == "paused" and (await sql("SELECT urgent FROM human_tasks WHERE kind = 'danger'"))[0]["urgent"]
    assert "112" in thread(r["view"], "sms")[0]["text"]


async def test_do_not_call_also_stops_messages(engine, call, sql):
    c = await call("V5")
    await c.say("Do not call me again")
    task = (await sql("SELECT id FROM human_tasks WHERE kind = 'do_not_call'"))[0]
    await engine.resolve(task["id"], "keep")
    assert not await sql("SELECT 1 FROM messages")


async def test_confirmation_and_a_change_of_mind_afterwards(engine, call, sql):
    c = await call("V1")
    await c.press("1")
    view = (await c.hang_up())["view"]
    sent = open_message(view)
    assert sent["buttons"][0]["value"] == "change" and "10 se 12" in sent["text"]
    r = await c.write("key", "change", sent["id"])
    assert r["view"]["result"] == "confirmed" and r["ended"]  # nothing changes by itself
    assert (await sql("SELECT kind, quote FROM human_tasks"))[0] == {"kind": "late", "quote": sent["buttons"][0]["label"]}


async def test_a_person_takes_over_types_and_decides(engine, call, sql):
    c = await call("V1")
    with pytest.raises(Refused):
        await engine.say(c.case_id, "too-early", "Hello")
    r = await c.do("takeover")
    assert r["view"]["with_person"] and not r["ended"] and r["view"]["status"] == "paused"
    for _ in range(2):  # the same line sent twice is said once
        await engine.say(c.case_id, "p1", "Hello, this is Asha from Sahaj.")
    r = await c.say("please come on time")
    assert r["says"] == [] and not r["ended"]
    said = [(t["who"], t["text"]) for t in r["view"]["timeline"] if t["kind"] == "line"][-2:]
    assert said == [("person", "Hello, this is Asha from Sahaj."), ("customer", "please come on time")]
    task = (await sql("SELECT id FROM human_tasks WHERE kind = 'takeover'"))[0]
    await engine.resolve(task["id"], "keep", "agreed on the phone")
    view = await engine.view(c.case_id)
    assert view["ended"] and not view["with_person"] and view["result"] == "confirmed" and view["tasks"][0]["resolution"].endswith("phone")
    with pytest.raises(Refused):
        await c.do("takeover")


async def test_danger_is_heard_while_a_person_has_the_call(engine, call, sql):
    c = await call("V1")
    await c.do("takeover")
    await c.say("there is smoke now")
    assert await sql("SELECT 1 FROM human_tasks WHERE kind = 'danger' AND urgent")
    r = await c.hang_up()
    assert r["ended"] and not r["view"]["with_person"] and r["view"]["status"] == "paused"


async def test_labels_after_the_call_and_a_correction(engine, call, sql):
    engine.brain.labels = Review(why="too_costly", mood="annoyed", unsure=0.9, repeated=0.1, wants_person=0.2)
    c = await call("V1")
    await c.say(engine.brain.learn("haan theek hai", answer="yes", commitment="firm"))
    await c.hang_up()
    await engine.review_calls()
    view = await engine.view(c.case_id)
    assert view["disposition"]["why"] == "too_costly" and "unsure" in view["disposition"]["flags"] and view["result"] == "confirmed"
    await engine.correct(c.case_id, "why", "not_said")
    view = await engine.view(c.case_id)
    assert view["disposition"]["why"] == "not_said" and view["disposition"]["corrected"] == ["why"]
    assert (await sql("SELECT why FROM dispositions"))[0]["why"] == "too_costly"  # both are kept
    with pytest.raises(Refused):
        await engine.correct(c.case_id, "why", "whatever")


async def test_labels_wait_when_the_reader_is_down(engine, call, sql):
    c = await call("V1")
    await c.say(engine.brain.learn("haan", answer="yes", commitment="firm"))
    await c.hang_up()
    engine.brain.down = True
    await engine.review_calls()
    assert (await engine.view(c.case_id))["disposition"]["why"] is None
    assert (await sql("SELECT tries FROM outbox WHERE kind = 'review'"))[0]["tries"] == 1


async def test_lists_for_the_page(engine, call):
    c = await call("V8")
    await c.press("2")
    await c.hang_up()
    async with engine.pool.connection() as conn:
        calls = (await read.calls_view(conn))["calls"]
        board = await read.board_view(conn, False)
    assert [x["visit_id"] for x in calls[:10]] == [f"V{n}" for n in range(1, 11)] and calls[10]["purpose"] == "offer"
    assert calls[0]["status"] == "ready" and calls[0]["case_id"] is None and calls[7]["result"] == "cancelled"
    assert board["summary"] == {"total": 10, "settled": 1, "not_called": 9, "refilled": 0, "needs_you": 0}
    assert "Rohan Mehta" in (await engine.view(c.case_id))["next"][0]["text"] and board["latest"]
