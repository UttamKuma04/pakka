"""What must hold when things go wrong: double booking, repeats, late words, outages, fair offers."""

import asyncio

import pytest
from conftest import Caller

from pakka.contracts import Event
from pakka.engine import Refused
from pakka.store import board
from pakka.store.board import Slot, fit, order_waiting


async def test_one_slot_one_winner(engine, call):
    for n in range(1, 10):
        await engine.new_call(f"V{n}")

    async def grab(n: int) -> bool:
        async with engine.pool.connection() as conn:
            return await board.hold(conn, f"call-V{n}", Slot("tomorrow", 16, "ravi"), "ac", 60)

    assert sum(await asyncio.gather(*(grab(n) for n in range(1, 10)))) == 1


async def test_same_event_twice(engine, call, sql):
    c = await call("V1")
    event = Event(event_id="same", type="key", value="7")
    first, second = await asyncio.gather(engine.send(c.case_id, event), engine.send(c.case_id, event))
    assert first["says"] == second["says"] and first["view"]["timeline"] == second["view"]["timeline"]


async def test_late_words_never_erase_the_pause(engine, call, sql):
    c = await call("V8")
    await c.say("burning smell aa rahi hai")
    r = await c.say("Do not call me again")
    assert r["view"]["status"] == "paused" and await sql("SELECT 1 FROM do_not_call")
    task = (await sql("SELECT id FROM human_tasks WHERE kind = 'danger'"))[0]
    await engine.resolve(task["id"], "keep")
    assert (await engine.view(c.case_id))["result"] == "confirmed"


async def test_cancel_frees_the_slot_for_the_person_with_fewest_options(engine, call, sql):
    c = await call("V8")  # microwave, 2 to 4
    await c.press("2")
    assert await sql("SELECT 1 FROM schedule WHERE visit_id = 'V8'")  # not given up during the call
    await c.hang_up()
    offer = (await sql("SELECT * FROM offers"))[0]
    assert offer["waiting_id"] == "W4" and "only waiting customer" not in offer["why"]
    o = Caller(engine, offer["case_id"])
    await o.start()
    await o.press("2")  # no thanks
    offers = await sql("SELECT waiting_id, result FROM offers ORDER BY case_id")
    assert {(x["waiting_id"], x["result"]) for x in offers} == {("W4", "declined"), ("W1", "asking")}
    o = Caller(engine, next(x["case_id"] for x in await sql("SELECT case_id FROM offers WHERE result = 'asking'")))
    await o.start()
    await o.press("1")
    assert (await o.hang_up())["view"]["result"] == "filled"
    assert (await sql("SELECT state, visit_id FROM schedule WHERE window_start = 14 AND visit_id = 'W1'"))[0]["state"] == "booked"


async def test_technicians_swap_inside_a_window(engine, call, sql):
    c = await call("V7")  # Ravi's fridge at 2 to 4; the waiting customer needs a washing machine repair
    await c.press("2")
    await c.hang_up()
    offer = (await sql("SELECT * FROM offers"))[0]
    assert offer["waiting_id"] == "W1" and "swap" in offer["why"]
    o = Caller(engine, offer["case_id"])
    await o.start()
    await o.press("1")
    await o.hang_up()
    rows = {r["visit_id"]: r["technician_id"] for r in await sql("SELECT * FROM schedule WHERE window_start = 14")}
    assert rows["W1"] == "imran" and rows["V6"] == "ravi"


async def test_nobody_answers_the_offers(engine, call, sql):
    c = await call("V8")
    await c.press("2")
    await c.hang_up()
    for _ in range(5):
        asking = await sql("SELECT case_id FROM offers WHERE result = 'asking'")
        if not asking:
            break
        await Caller(engine, asking[0]["case_id"]).do("no_answer", "no answer")
    assert len(await sql("SELECT 1 FROM offers")) == 2  # each person once, then it stops
    assert not await sql(
        "SELECT 1 FROM schedule WHERE window_start = 14 AND technician_id = 'salma' AND day = (SELECT day FROM day_status WHERE label = 'tomorrow')"
    )


async def test_second_reading_can_stop_a_cancel(engine, call, sql):
    c = await call("V2")
    await c.say(engine.brain.learn("cancel it", visit_intent="cancel", commitment="firm"))
    engine.brain.second = "keep"
    assert (await c.hang_up())["view"]["result"] == "with_human"
    assert await sql("SELECT 1 FROM schedule WHERE visit_id = 'V2'")


async def test_models_down_keys_still_work(engine, call):
    engine.brain.down = True
    c = await call("V2")
    r = await c.say("haan ji theek hai")
    assert "keys" in r["says"][0]["text"]
    await c.press("1")
    assert (await c.hang_up())["view"]["result"] == "confirmed"


async def test_mongo_down_calls_continue(engine, call, sql, monkeypatch):
    from pakka.store import records

    async def broken(*_):
        raise ConnectionError

    monkeypatch.setattr(records, "_save_call", broken)
    monkeypatch.setattr(records, "_save_decision", broken)
    c = await call("V8")
    await c.press("2")
    assert (await c.hang_up())["view"]["result"] == "cancelled"
    assert await sql("SELECT 1 FROM outbox WHERE done_at IS NULL")
    assert await sql("SELECT 1 FROM offers")  # the freed slot is still offered
    monkeypatch.undo()
    await records.work_outbox(engine.pool, engine.mongo)
    assert (await engine.mongo.calls.find_one({"_id": c.case_id}))["result"] == "cancelled"


async def test_person_moves_a_visit(engine, call, sql):
    c = await call("V1")
    await c.hang_up()
    task = (await sql("SELECT id FROM human_tasks"))[0]["id"]
    with pytest.raises(Refused):
        await engine.resolve(task, "move", day="tomorrow", window=14)  # full
    await engine.resolve(task, "move", day="tomorrow", window=16)
    assert (await engine.view(c.case_id))["result"] == "moved"
    assert len(await sql("SELECT 1 FROM schedule WHERE visit_id = 'V1'")) == 1


async def test_close_the_day_accounts_for_everyone(engine, call, sql):
    c = await call("V8")
    await c.press("2")
    await c.hang_up()
    live = await call("V1")
    await live.press("3")  # left in the middle
    report = await engine.close_day()
    groups = {k: v for k, v in report.items() if k not in ("total", "rows")}
    assert report["total"] == sum(groups.values()) == 14
    assert groups["cancelled"] == 1 and groups["still_waiting"] == 4 and groups["with_human"] == 9
    assert not await sql("SELECT 1 FROM schedule WHERE state = 'held'")
    with pytest.raises(Refused):
        await call("V2")


def test_fit_moves_as_few_as_possible():
    techs = {"ravi": {"ac", "fridge"}, "salma": {"washing_machine", "fridge"}, "imran": {"ac", "washing_machine"}}
    assert fit(["ac", "fridge"], techs, ["imran", "salma"]) == ["imran", "salma"]
    assert fit(["fridge", "fridge", "fridge"], techs, [None] * 3) is None


def test_waiting_order():
    rows = [{"id": "a", "windows": [10, 12], "waiting_since": 1}, {"id": "b", "windows": [10], "waiting_since": 2}]
    assert [r["id"] for r in order_waiting(rows)] == ["b", "a"]


# --- crashes, races and people deciding -------------------------------------------------------------------


async def _offer(engine, sql, waiting: str) -> Caller:
    rows = await sql("SELECT case_id FROM offers WHERE waiting_id = %s AND result = 'asking'", waiting)
    return Caller(engine, rows[0]["case_id"])


async def _cancel(call, *visits: str) -> None:
    for visit in visits:
        c = await call(visit)
        await c.press("2")
        await c.hang_up()


async def _offer_4_pm(engine, call) -> Caller:
    c = await call("V1")
    await c.press("3")
    await c.say(engine.brain.learn("4 pm", windows=[16], day="tomorrow", visit_intent="change_time", commitment="firm"))
    return c


async def test_crash_before_the_answer_is_saved_never_acts_twice(engine, call, monkeypatch):
    c = await _offer_4_pm(engine, call)

    async def crash(*_):
        raise RuntimeError

    monkeypatch.setattr(engine, "_after", crash)
    event = Event(event_id="k2", type="key", value="2")  # keep my old time; on the next menu 2 would be "cancel"
    with pytest.raises(RuntimeError):
        await engine.send(c.case_id, event)
    monkeypatch.undo()
    again = await engine.send(c.case_id, event)
    assert again["view"]["choice"] == "keep" and "rahegi" in again["says"][0]["text"]
    assert (await c.hang_up())["view"]["result"] == "confirmed"


async def test_crash_in_the_middle_of_a_turn_goes_on_from_there(engine, call, monkeypatch):
    c = await call("V2")
    real, engine.brain.understand = engine.brain.understand, None  # a bug, not a model error: the step fails
    event = Event(event_id="s1", type="speech", value=engine.brain.learn("yes please", answer="yes", commitment="firm"))
    with pytest.raises(TypeError):
        await engine.send(c.case_id, event)
    engine.brain.understand = real
    r = await engine.send(c.case_id, event)
    assert r["view"]["choice"] == "keep" and [t["text"] for t in r["view"]["timeline"]].count("yes please") == 1


async def test_person_can_give_the_slot_the_customer_already_took(engine, call, sql):
    c = await _offer_4_pm(engine, call)
    await c.press("1")
    engine.brain.second = None  # no second reading, so a person decides
    await c.hang_up()
    assert (await sql("SELECT state FROM schedule WHERE window_start = 16 AND case_id = 'call-V1'"))[0]["state"] == "accepted"
    task = (await sql("SELECT id FROM human_tasks WHERE blocking"))[0]["id"]
    await engine.resolve(task, "move", day="tomorrow", window=16)
    assert (await engine.view(c.case_id))["result"] == "moved"


async def test_two_people_one_task(engine, call, sql):
    c = await call("V1")
    await c.hang_up()
    task = (await sql("SELECT id FROM human_tasks"))[0]["id"]
    both = await asyncio.gather(
        engine.resolve(task, "move", day="tomorrow", window=16), engine.resolve(task, "move", day="day_after", window=10),
        return_exceptions=True,
    )  # fmt: skip
    assert sum(isinstance(r, Refused) for r in both) == 1
    assert len(await sql("SELECT 1 FROM schedule WHERE visit_id = 'V1' OR case_id = 'call-V1'")) == 1


@pytest.mark.parametrize("step", ["hand_over", "commit"])
async def test_a_persons_decision_survives_a_crash(engine, call, sql, monkeypatch, step):
    from pakka.agents import decision

    real = getattr(decision, step)

    async def crash(*args):
        if step == "hand_over":
            await real(*args)
        raise RuntimeError

    c = await call("V1")
    if step == "hand_over":
        monkeypatch.setattr(decision, step, crash)
        with pytest.raises(RuntimeError):
            await c.hang_up()
    else:
        await c.hang_up()
        monkeypatch.setattr(decision, step, crash)
        with pytest.raises(RuntimeError):
            await engine.resolve((await sql("SELECT id FROM human_tasks"))[0]["id"], "free")
    monkeypatch.undo()
    await engine.resolve((await sql("SELECT id FROM human_tasks"))[0]["id"], "keep")
    assert (await engine.view(c.case_id))["result"] == "confirmed"


async def test_a_promised_swap_cannot_be_made_impossible(engine, call, sql):
    await _cancel(call, "V7")  # W1 is offered 2 to 4, which needs Imran to swap in
    w1 = await _offer(engine, sql, "W1")
    await _cancel(call, "V6")  # Imran becomes free at 2 to 4
    c = await call("V2")
    await c.press("3")
    r = await c.say(engine.brain.learn("2 pm", windows=[14], day="tomorrow", visit_intent="change_time", commitment="firm"))
    assert (r["view"]["offer"]["day"], r["view"]["offer"]["window"]) != ("tomorrow", 14)
    await w1.start()
    await w1.press("1")
    assert (await w1.hang_up())["view"]["result"] == "filled"


async def test_a_yes_that_cannot_be_booked_goes_to_a_person_and_the_day_closes(engine, call, sql, monkeypatch):
    await _cancel(call, "V8")
    w4 = await _offer(engine, sql, "W4")
    await w4.start()
    await w4.press("1")

    async def gone(*_):
        raise board.SlotGone

    monkeypatch.setattr(board, "fill", gone)
    r = await w4.hang_up()
    assert r["view"]["status"] == "paused" and "can no longer be given" in r["view"]["reason"]
    with pytest.raises(Refused):
        await engine.resolve((await sql("SELECT id FROM human_tasks WHERE blocking"))[0]["id"], "keep")
    assert (await engine.close_day())["total"] == 14


async def test_one_broken_case_does_not_stop_the_day(engine, call, monkeypatch):
    from pakka.agents import decision

    c = await call("V1")
    await c.press("1")
    real = decision.commit

    async def crash(turn, transcript):
        if turn.case["id"] == "call-V1":
            raise RuntimeError
        return await real(turn, transcript)

    monkeypatch.setattr(decision, "commit", crash)
    report = await engine.close_day()
    assert report["total"] == 14 and next(r for r in report["rows"] if r["id"] == "V1")["result"] == "with_human"


async def test_nobody_is_offered_two_slots_at_once(engine, call, sql):
    a, b = await call("V6"), await call("V10")
    await a.press("2")
    await b.press("2")
    await asyncio.gather(a.hang_up(), b.hang_up())
    asked = [r["waiting_id"] for r in await sql("SELECT waiting_id FROM offers WHERE result = 'asking'")]
    assert asked and len(asked) == len(set(asked))


async def test_reset_during_a_turn_leaves_nothing_behind(engine, call):
    c = await call("V1")
    real = engine.brain.understand

    async def slow(*args):
        await asyncio.sleep(0.3)
        return await real(*args)

    engine.brain.understand = slow
    talking = asyncio.create_task(c.say(engine.brain.learn("not home", visit_intent="cannot_make_it", commitment="firm")))
    await asyncio.sleep(0.1)
    await engine.reset()
    await asyncio.gather(talking, return_exceptions=True)
    engine.brain.understand = real
    r = await (await call("V1")).press("1")
    assert sum(t["kind"] == "line" for t in r["view"]["timeline"]) == 4 and r["view"]["choice"] == "keep"  # opening, key, two lines


async def test_every_case_with_a_task_is_in_the_human_query(engine, call, sql):
    c = await call("V2")
    await c.say(engine.brain.learn("How much will it cost?", question="repair cost"))
    await c.press("1")
    await c.hang_up()
    record = await engine.mongo.calls.find_one({"_id": c.case_id})
    assert record["sent_to_human"] and record["tasks"][0]["kind"] == "price" and record["result"] == "confirmed"


async def test_open_slots_say_why(engine, call, sql):
    from pakka.settings import ROOT

    await _cancel(call, "V1")
    for _ in range(2):
        asking = await sql("SELECT case_id FROM offers WHERE result = 'asking'")
        await Caller(engine, asking[0]["case_id"]).do("no_answer", "no answer")
    rows = await sql((ROOT / "queries" / "schedule.sql").read_text())
    assert all(r["reason"] for r in rows)
    assert next(r for r in rows if r["technician"] == "Ravi" and r["window"] == "10:00-12:00")["reason"] == "Left open: nobody left to ask"


async def test_tables_of_an_older_version_are_replaced(engine, sql):
    from pakka.store import db

    assert not await db.make_tables(engine.pool)  # nothing to do on a normal start
    await sql("INSERT INTO do_not_call (phone, quote) VALUES ('1', 'x') RETURNING 1")
    async with engine.pool.connection() as conn:
        await conn.execute("ALTER TABLE technician_windows DROP COLUMN open_reason")
        await conn.execute("COMMENT ON TABLE schedule IS 'older'")
    assert await db.make_tables(engine.pool)
    await engine.reset()
    assert await sql("SELECT open_reason FROM technician_windows LIMIT 1") and len(await sql("SELECT 1 FROM visits")) == 14
