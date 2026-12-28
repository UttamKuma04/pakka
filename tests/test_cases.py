"""The eight cases of the brief, checked on the final database state."""


async def slot_of(sql, visit):
    rows = await sql("SELECT d.label, s.window_start AS w FROM schedule s JOIN day_status d USING (day) WHERE visit_id = %s", visit)
    return (rows[0]["label"], rows[0]["w"]) if rows else None


async def test_1_wrong_key(call, sql):
    c = await call("V2")
    r = await c.press("7")
    assert "not valid" in r["says"][0]["text"] and "Press 1" in r["says"][1]["text"]
    assert (await sql("SELECT value FROM call_responses WHERE type = 'key'"))[0]["value"] == "7"
    await c.press("1")
    assert (await c.hang_up())["view"]["result"] == "confirmed"


async def test_1b_two_wrong_keys_go_to_a_person(call, sql):
    c = await call("V2")
    await c.press("7")
    r = await c.press("9")
    assert r["ended"] and r["view"]["result"] == "with_human" and await slot_of(sql, "V2") == ("tomorrow", 10)


async def test_2_no_answer(engine, sql):
    from conftest import Caller

    c = Caller(engine, await engine.new_call("V2"))
    r = await c.do("no_answer", "busy")
    assert r["view"]["status"] == "retry"
    r = await c.do("no_answer", "no answer")
    assert r["view"]["status"] == "paused" and r["view"]["attempt"] == 2
    assert await slot_of(sql, "V2") == ("tomorrow", 10)  # never given away
    assert [a["outcome"] for a in await sql("SELECT outcome FROM call_attempts ORDER BY attempt")] == ["busy", "no_answer"]


async def test_3_yes_taken_back(engine, call, sql):
    c = await call("V1")
    await c.press("1")
    r = await c.say(engine.brain.learn("Actually, I will not be home", visit_intent="cannot_make_it", commitment="firm"))
    visit = [s for s in r["view"]["statements"] if s["topic"] == "visit"]
    assert [s["status"] for s in visit] == ["replaced", "active"] and r["view"]["awaiting"] == "change_or_cancel"
    r = await c.hang_up()  # not settled: nothing changes, a person decides
    assert r["view"]["result"] == "with_human" and await slot_of(sql, "V1") == ("tomorrow", 10)


async def test_3b_yes_taken_back_then_cancelled(engine, call, sql):
    c = await call("V1")
    await c.press("1")
    await c.say(engine.brain.learn("Actually, I will not be home", visit_intent="cannot_make_it", commitment="firm"))
    await c.press("2")
    engine.brain.expect = "cancel"
    assert (await c.hang_up())["view"]["result"] == "cancelled" and await slot_of(sql, "V1") is None


async def test_4_vague_time_gets_a_real_offer(engine, call, sql):
    c = await call("V1")
    r = await c.say(engine.brain.learn("Come sometime after lunch, maybe", commitment="soft", windows=[14, 16]))
    assert r["view"]["offer"]["window"] == 16 and r["view"]["awaiting"] == "take_slot"
    assert await slot_of(sql, "V1") == ("tomorrow", 10)  # the old slot is still theirs
    r = await c.say(engine.brain.learn("hmm maybe", answer="yes", commitment="soft"))
    assert r["view"]["awaiting"] == "take_slot"  # a soft yes is not a yes
    await c.press("1")
    engine.brain.expect = "move"
    assert (await c.hang_up())["view"]["result"] == "moved" and await slot_of(sql, "V1") == ("tomorrow", 16)


async def test_5_full_slot(engine, call, sql):
    c = await call("V3")
    await c.press("3")
    r = await c.say(engine.brain.learn("2 to 4 please", commitment="firm", windows=[14]))
    assert "is full" in r["says"][-1]["text"] and r["view"]["offer"]["window"] == 16
    await c.press("2")  # keep the old time
    assert (await c.hang_up())["view"]["result"] == "confirmed" and await slot_of(sql, "V3") == ("tomorrow", 12)
    assert not await sql("SELECT 1 FROM schedule WHERE state <> 'booked'")


async def test_5b_spoken_yes_wins_over_change_time(engine, call, sql):
    """Seen live: Haiku reads "yes, I will take it" as answer=yes and visit_intent=change_time."""
    c = await call("V3")
    await c.press("3")
    await c.say(engine.brain.learn("2 to 4 please", commitment="firm", windows=[14]))
    await c.say(engine.brain.learn("yes, I will take it", answer="yes", visit_intent="change_time", commitment="firm"))
    engine.brain.expect = "move"
    assert (await c.hang_up())["view"]["result"] == "moved" and await slot_of(sql, "V3") == ("tomorrow", 16)


async def test_6_burning_smell(call, sql):
    c = await call("V8")
    r = await c.say("There is a burning smell from the machine")
    assert r["ended"] and "112" in r["says"][0]["text"] and len(r["says"]) == 1
    task = (await sql("SELECT * FROM human_tasks"))[0]
    assert task["urgent"] and task["blocking"] and await slot_of(sql, "V8") == ("tomorrow", 14)


async def test_7_cost_question(engine, call, sql):
    c = await call("V2")
    r = await c.say(engine.brain.learn("How much will the repair cost?", question="repair cost"))
    assert r["view"]["awaiting"] == "menu" and "Press 1" in r["says"][-1]["text"]  # the open question is asked again
    await c.press("1")
    assert (await c.hang_up())["view"]["result"] == "confirmed"
    task = (await sql("SELECT * FROM human_tasks WHERE kind = 'price'"))[0]
    assert not task["blocking"]


async def test_8_do_not_call(engine, call, sql):
    import pytest

    from pakka.engine import Refused

    c = await call("V5")
    r = await c.say("Do not call me again")
    assert r["ended"] and await sql("SELECT 1 FROM do_not_call") and await slot_of(sql, "V5") == ("tomorrow", 12)
    assert (await sql("SELECT do_not_phone FROM human_tasks"))[0]["do_not_phone"]
    await engine.reset()
    async with engine.pool.connection() as conn:
        await conn.execute("INSERT INTO do_not_call SELECT phone, 'x' FROM customers WHERE id = 'C-V5'")
    with pytest.raises(Refused):
        await call("V5")
