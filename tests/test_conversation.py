"""Ways real people answer: changing their mind, asking in the same breath, naming a time twice, being vague."""

import pytest


def texts(reply: dict) -> str:
    return " ".join(s["text"] for s in reply["says"])


async def slot_of(sql, visit):
    rows = await sql("SELECT s.window_start AS w, d.label FROM schedule s JOIN day_status d USING (day) WHERE visit_id = %s", visit)
    return (rows[0]["label"], rows[0]["w"]) if rows else None


async def test_question_with_the_last_answer_is_still_answered(engine, call, sql):
    learn = engine.brain.learn
    c = await call("V2")
    await c.press("1")
    await c.say(learn("it does not spin", problem="does not spin"))
    await c.say(learn("near the temple", landmark="temple"))
    r = await c.say(learn("Yes that is fine. How much will it cost?", answer="yes", question="repair cost"))
    assert [s["text"] for s in r["says"]][-2:] == ["A person will tell you the cost.", "Thank you. Goodbye."]
    assert r["view"]["result"] == "confirmed" and (await sql("SELECT kind FROM human_tasks"))[0]["kind"] == "price"


async def test_naming_a_time_again_is_never_called_full(engine, call, sql):
    learn = engine.brain.learn
    late = learn("4 to 6", visit_intent="change_time", windows=[16], commitment="firm")
    c = await call("V1")
    await c.press("3")
    await c.say(late)
    await c.press("3")  # no, another time
    r = await c.say(late)  # then the same time after all
    assert "bhar chuka" not in texts(r) and r["view"]["offer"]["window"] == 16
    await c.press("1")
    await c.say(learn("change it again", visit_intent="change_time"))
    r = await c.say(learn("no, leave it at 4 to 6", answer="no", windows=[16], commitment="firm"))
    assert r["view"]["offer"]["window"] == 16  # the slot they already accepted
    await c.press("1")
    engine.brain.expect = "move"
    assert (await c.hang_up())["view"]["result"] == "moved" and await slot_of(sql, "V1") == ("tomorrow", 16)


async def test_naming_the_offered_time_is_checked_once_then_taken(engine, call):
    late = engine.brain.learn("4 to 6", visit_intent="change_time", windows=[16], commitment="firm")
    c = await call("V1")
    await c.press("3")
    await c.say(late)
    assert (await c.say(late))["view"]["awaiting"] == "take_slot"
    assert (await c.say(late))["view"]["choice"] == "move"


async def test_the_time_they_cannot_do_is_not_offered(engine, call):
    c = await call("V3")
    r = await c.say(engine.brain.learn("I cannot do 12 to 2", visit_intent="cannot_make_it", windows=[12], commitment="firm"))
    assert r["view"]["awaiting"] == "change_or_cancel" and "full" not in texts(r) and "already fits" not in texts(r)


@pytest.mark.parametrize("first", ["cancel", "move"])
async def test_hanging_up_while_reconsidering_changes_nothing(engine, call, sql, first):
    learn = engine.brain.learn
    c = await call("V1")
    if first == "cancel":
        await c.press("2")
    else:
        await c.say(learn("after lunch", visit_intent="change_time", windows=[14, 16]))
        await c.press("1")
    r = await c.say(learn("no, 10 to 12 is better", visit_intent="change_time", windows=[10], commitment="firm"))
    assert r["view"]["awaiting"] == "take_slot" and r["view"]["offer"].get("current")
    engine.brain.expect = first
    assert (await c.hang_up())["view"]["result"] == "with_human" and await slot_of(sql, "V1") == ("tomorrow", 10)


async def test_keys_of_an_older_menu_do_nothing(engine, call, sql):
    c = await call("V1")
    await c.press("3")
    await c.say(engine.brain.learn("2 to 4", windows=[14], commitment="firm"))
    await c.press("2")  # keep my old time
    r = await c.press("2")  # pressed again: must not become "cancel"
    assert r["view"]["choice"] == "keep" and r["view"]["menu"] == []
    assert (await sql("SELECT meaning FROM call_responses WHERE value = '2' ORDER BY at"))[1]["meaning"] == "wrong_key"


async def test_after_a_plain_yes_the_menu_still_works(engine, call):
    c = await call("V2")
    r = await c.press("1")
    assert [m["key"] for m in r["view"]["menu"]] == ["1", "2", "3"]
    assert (await c.press("2"))["view"]["choice"] == "cancel"


async def test_do_not_cancel_keep_it(engine, call, sql):
    c = await call("V2")
    await c.press("2")
    await c.say(engine.brain.learn("no no, keep it", answer="no", visit_intent="confirm", commitment="firm"))
    assert (await c.hang_up())["view"]["result"] == "confirmed"


async def test_explaining_a_cancel_does_not_reopen_it(engine, call, sql):
    c = await call("V2")
    await c.press("2")
    engine.brain.expect = "cancel"
    r = await c.say(engine.brain.learn("yes, I will not be home", answer="yes", visit_intent="cannot_make_it", commitment="firm"))
    assert r["ended"] and r["view"]["result"] == "cancelled"


async def test_vague_answers_reach_a_person(engine, call):
    c = await call("V2")
    await c.press("3")
    vague = engine.brain.learn("some other time", visit_intent="change_time")
    await c.say(vague)
    assert (await c.say(vague))["view"]["result"] == "with_human"


async def test_waiting_customer_takes_back_a_yes(engine, call, sql):
    from conftest import Caller

    c = await call("V8")
    await c.press("2")
    await c.hang_up()
    o = Caller(engine, (await sql("SELECT case_id FROM offers"))[0]["case_id"])
    await o.start()
    await o.press("1")
    r = await o.say(engine.brain.learn("no, cancel it", visit_intent="cancel", commitment="firm"))
    assert r["view"]["result"] == "declined" and not await sql("SELECT 1 FROM visits WHERE source = 'waiting_list'")
