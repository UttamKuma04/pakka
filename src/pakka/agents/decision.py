"""The decision agent: read the call again, commit, pass freed slots on, and close the day.

Every step can safely run twice, because LangGraph repeats a step after a crash.
"""

from datetime import UTC, datetime

from psycopg import AsyncConnection

from pakka.agents.dialogue import SLOT_WENT, Turn
from pakka.contracts import Heard
from pakka.lines import appliance_words, button, line, message, slot_words
from pakka.store import board, records

OUTCOMES = {
    "keep": "keep the visit", "move": "move the visit", "cancel": "cancel the visit",
    "take": "take the slot", "decline": "refuse the slot", "unclear": "not clear",
}  # fmt: skip
DAY_CLOSED, WENT_SILENT = "day closed", "line went silent"
BLOCKED = "asked us not to call"
NOT_A_NO = {DAY_CLOSED: "day_closed", BLOCKED: "do_not_call"}  # an offer that ended before we could ask
ENDED_BY_US = {  # the value of a hang-up that Pakka made itself: never say the customer did it
    DAY_CLOSED: "The day closed",
    WENT_SILENT: "The line went silent",
    "call too long": "The call reached its time limit",
    "call broke": "The call broke on our side",
}
VISIT_STATUS = {"keep": "confirmed", "move": "moved", "cancel": "cancelled"}
RESULT = {"keep": "confirmed", "move": "moved", "cancel": "cancelled", "take": "filled"}


def for_person(kind: str, reason: str, quote: str | None = None) -> dict:
    return {"kind": kind, "reason": reason, "quote": quote, "urgent": False, "do_not_phone": False}


def settle_hangup(turn: Turn) -> None:
    """The line went dead. A clear choice counts; anything half-decided goes to a person."""
    s = turn.s
    s["ended"] = True
    if s.get("human") or s["choice"] in ("keep", "move", "cancel", "take", "decline"):
        return
    left = "Stopped replying in WhatsApp" if turn.written else "Hung up"
    if s["event"]["type"] == "hangup" and not (turn.written and s["event"]["value"] == WENT_SILENT):
        left = ENDED_BY_US.get(s["event"]["value"], left)
    if turn.case["purpose"] == "offer":
        s |= {"choice": "decline", "reason": f"{left} without a clear yes"}
    else:
        s["human"] = for_person(
            "unclear", f"{left} while the time was still open" if s["choice"] == "open" else f"{left} before they chose"
        )


async def read_again(turn: Turn, transcript: list[dict]) -> None:
    """A second, independent reading before anything is given up. It can stop a decision, never make one."""
    s = turn.s
    if not s["spoke"] or s.get("human") or s["choice"] not in ("keep", "move", "cancel", "take"):
        return
    second = await turn.brain.read_again([Heard(who=t["who"], text=t["text"]) for t in transcript], turn.context(), s["choice"])
    if second is None:
        if s["choice"] == "keep":  # nothing is given up
            return turn.note("read_again", "The second reading was not available. Keeping the visit is safe without it")
        problem = "Second reading was not available"
    elif second.outcome == s["choice"]:
        return turn.note("read_again", f"A second reading of the whole call agrees: {OUTCOMES[second.outcome]}")
    else:
        problem = f"Two readings disagree: {OUTCOMES[s['choice']]}, or {OUTCOMES[second.outcome]}"
    turn.note("read_again", problem)
    s["human"] = for_person("unclear", problem, second.quote if second else None)


async def hand_over(turn: Turn, transcript: list[dict]) -> None:
    """Create the person's task. The booked slot stays exactly as it was."""
    s, case, why = turn.s, turn.case, turn.s["human"]
    s |= {"result": "with_human", "reason": why["reason"], "slot_lost": False}
    turn.note("human", why["reason"])
    async with turn.pool.connection() as conn, conn.transaction():
        await records.lock_offers(conn)
        await board.lock_case(conn, case["id"])
        await records.add_task(conn, case["id"], why["kind"], why["reason"], why["quote"], blocking=True,
                               urgent=why["urgent"], do_not_phone=why["do_not_phone"])  # fmt: skip
        taken_over = why["kind"] == "takeover"  # the customer is still on the line
        await conn.execute(
            "UPDATE cases SET status = 'paused', result = 'with_human', reason = %s, with_person = %s WHERE id = %s",
            (why["reason"], taken_over, case["id"]),
        )
        if why["kind"] == "danger":
            await records.promise_message(conn, case["id"], "safety", line("safety", turn.lang), turn.lang, channel="sms")
        if case["visit_id"]:
            await _save_details(conn, turn, "unconfirmed")
            await conn.execute(
                "UPDATE schedule SET reason = %s, quote = %s WHERE visit_id = %s AND state = 'booked'",
                (f"Slot kept, NOT confirmed: {_lower(why['reason'])}", why["quote"], case["visit_id"]),
            )
        else:
            await conn.execute("UPDATE offers SET result = 'with_human' WHERE case_id = %s", (case["id"],))
            if s["choice"] != "take" and not taken_over:  # no yes yet, so the slot goes to the next person
                await _pass_on_offer(conn, turn, f"{case['name']} needs a person")
        if taken_over:  # they are talking about this time right now, so it stays theirs. The call is labelled when it ends
            await board.renew_holds(conn, case["id"], records.OFFER_RINGS_FOR)
        else:
            await board.release_holds(conn, case["id"])
            await close_attempt(conn, case["id"], "no_answer" if s["event"]["type"] == "no_answer" else "answered")
            await records.promise(conn, "review", case["id"], {})
        await records.look_again(conn)
        await records.promise(conn, "transcript", case["id"], document(turn, transcript, "paused"))


async def commit(turn: Turn, transcript: list[dict]) -> None:
    """Board, case result, reason and the promise to pass the slot on: all in one transaction."""
    s, case, choice = turn.s, turn.case, turn.s["choice"]
    person = s.get("by_human")
    said = _last_quote(s, "visit")
    missing = [d for d in ("problem", "landmark") if not s["details"].get(d)]
    not_told = f". Did not tell us: {', '.join(missing)}" if missing and not person else ""
    async with turn.pool.connection() as conn, conn.transaction():
        row = await (await conn.execute("SELECT status FROM cases WHERE id = %s FOR NO KEY UPDATE", (case["id"],))).fetchone()
        if row["status"] == "finished":
            return  # already committed before a restart
        await records.lock_offers(conn)
        await board.lock_case(conn, case["id"])
        freed, status = None, VISIT_STATUS.get(choice)
        if choice == "keep":
            reason = "Kept by our team after a call" if person else f"Customer confirmed ({said}){not_told}"
            await board.drop_unbooked(conn, case["id"])
            await conn.execute(
                "UPDATE schedule SET reason = %s, quote = %s WHERE visit_id = %s AND state = 'booked'", (reason, said, case["visit_id"])
            )
        elif choice == "move":
            asked = _last_quote(s, "time")
            wish = f'asked for "{asked}"; ' if asked and not person else ""
            new = await board.accepted_row(conn, case["id"])
            if new is None:
                raise board.SlotGone
            now = slot_words(new["label"], new["window_start"], "en")
            reason = f"Moved to {now}: {wish}" + ("agreed with our team" if person else f"closest free slot, said yes ({said}){not_told}")
            freed, _ = await board.move(conn, case["id"], case["visit_id"], reason, asked or said)
            await board.release_holds(conn, case["id"])
        elif choice == "cancel":
            reason = "Cancelled by our team after a call" if person else f"Customer cancelled ({said})"
            freed = await board.free_booking(conn, case["visit_id"])
            await board.drop_unbooked(conn, case["id"])
        elif choice == "take":
            offer = await _offer_row(conn, case["id"])
            agreed = "Agreed with our team" if person else f"Said yes ({said}){not_told}"
            reason = f"From the waiting list. {offer['why']}. {agreed}"
            status = "filled"
            await conn.execute(
                "INSERT INTO visits (id, customer_id, appliance, booked_for, source, status)"
                " SELECT %s, customer_id, appliance, %s, 'waiting_list', 'filled' FROM waiting_list WHERE id = %s",
                (case["waiting_id"], offer["day"], case["waiting_id"]),
            )
            await board.fill(conn, case["id"], case["waiting_id"], reason, said)
            await conn.execute("UPDATE waiting_list SET status = 'filled' WHERE id = %s", (case["waiting_id"],))
            await conn.execute("UPDATE offers SET result = 'accepted' WHERE case_id = %s", (case["id"],))
        else:  # decline: the slot goes to the next person
            reason = "Not booked, decided by our team" if person else s.get("reason") or "Did not want this slot"
            result = "no_answer" if s["event"]["type"] == "no_answer" else "slot_gone" if reason == SLOT_WENT else "declined"
            if not person:
                result = NOT_A_NO.get(s["event"]["value"], result)
            await board.drop_unbooked(conn, case["id"])
            s["result"] = result  # nobody "said no" when we never reached them
            await conn.execute("UPDATE offers SET result = %s WHERE case_id = %s", (result, case["id"]))
            await _pass_on_offer(conn, turn, f"{case['name']} did not take it")
        await records.look_again(conn)
        if status:
            await _save_details(conn, turn, status)
        if freed and freed["label"] == "tomorrow":
            key = f"{freed['technician_id']}-{freed['window_start']}-{case['id']}"
            verb = "moved" if choice == "move" else "cancelled"
            await _pass_on(conn, turn, key, 0, freed["window_start"], f"{case['name']} {verb}")
        s |= {"result": RESULT.get(choice, s["result"]), "reason": reason}
        turn.note("commit", reason)
        await conn.execute(
            "UPDATE cases SET status = 'finished', result = %s, reason = %s, finished_at = now() WHERE id = %s",
            (s["result"], reason, case["id"]),
        )
        if person:
            await conn.execute(
                "UPDATE human_tasks SET status = 'done', resolution = %s WHERE case_id = %s AND blocking AND status = 'open'",
                (person["action"] + (f": {person['note']}" if person.get("note") else ""), case["id"]),
            )
        await close_attempt(conn, case["id"], "no_answer" if s["event"]["type"] == "no_answer" else "answered")
        if choice != "decline" and not (turn.written and not person):
            await _confirm_in_writing(conn, turn, choice)
        await records.promise(conn, "transcript", case["id"], document(turn, transcript, "finished"))
        await records.promise(conn, "review", case["id"], {})


async def _confirm_in_writing(conn: AsyncConnection, turn: Turn, choice: str) -> None:
    """In the same transaction as the booking, so a message can never claim something that did not happen."""
    case, slots = turn.case, {"appliance": appliance_words(turn.case["appliance"], turn.lang)}
    buttons = []
    if choice != "cancel":
        booked = await board.booked_row(conn, case["visit_id"] or case["waiting_id"])
        slots["slot"] = slot_words(booked["label"], booked["window_start"], turn.lang)
        buttons = [button("change", "Something changed", turn.lang)]
    text = message(choice, turn.lang, **slots)
    await records.promise_message(conn, case["id"], "result", text, turn.lang, buttons=buttons)


async def _pass_on_offer(conn: AsyncConnection, turn: Turn, by: str) -> None:
    """This customer did not take the slot, so the next one is asked. Saying it twice (a crash, a person after a hand-over)
    changes nothing, because the number only depends on this offer's own place in the row."""
    offer = await _offer_row(conn, turn.case["id"])
    asked = await conn.execute(
        "SELECT count(*) AS n FROM offers o JOIN cases k ON k.id = o.case_id WHERE o.freed_key = %s"
        " AND k.created_at <= (SELECT created_at FROM cases WHERE id = %s)",
        (offer["freed_key"], turn.case["id"]),
    )
    await _pass_on(conn, turn, offer["freed_key"], (await asked.fetchone())["n"], offer["window_start"], by)


async def _pass_on(conn: AsyncConnection, turn: Turn, key: str, asked: int, window: int, by: str) -> None:
    """Promise to offer a freed slot. The outbox row survives a restart. `asked`: how many people were asked before."""
    turn.s["freed"] = f"{key}#{asked}"
    await records.promise(conn, "dispatch", turn.s["freed"], {"key": key, "window": window, "by": by})


async def _offer_row(conn: AsyncConnection, case_id: str) -> dict:
    return await (await conn.execute("SELECT * FROM offers WHERE case_id = %s", (case_id,))).fetchone()


async def _save_details(conn: AsyncConnection, turn: Turn, status: str) -> None:
    """After a person decided, a location shared in the meantime is newer than what the graph remembers."""
    d, case, landmark = turn.s["details"], turn.case, turn.s["details"].get("landmark")
    if turn.s.get("by_human"):
        shared = await conn.execute(
            "SELECT value FROM call_responses WHERE case_id = %s AND type = 'location' ORDER BY at DESC LIMIT 1", (case["id"],)
        )
        landmark = (await shared.fetchone() or {"value": landmark})["value"]
    await conn.execute(
        "UPDATE visits SET status = %s, problem = coalesce(%s, problem), landmark = coalesce(%s, landmark),"
        " preferred_time = coalesce(%s, preferred_time), version = version + 1 WHERE id = %s",
        (status, d.get("problem"), landmark, d.get("preferred_time"), case["visit_id"] or case["waiting_id"]),
    )


async def close_attempt(conn: AsyncConnection, case_id: str, outcome: str) -> None:
    await conn.execute(
        "UPDATE call_attempts SET outcome = %s, ended_at = now() WHERE case_id = %s AND ended_at IS NULL", (outcome, case_id)
    )


def _last_quote(state: dict, topic: str) -> str | None:
    return next((x["quote"] for x in reversed(state["statements"]) if x["topic"] == topic and x["status"] == "active"), None)


def _lower(text: str) -> str:
    return text[0].lower() + text[1:]


def document(turn: Turn, transcript: list[dict], status: str) -> dict:
    """The MongoDB record: everything that happened on this case, read as a whole. Its tasks are added when it is saved."""
    s, case = turn.s, turn.case
    return {
        "_id": case["id"], "purpose": case["purpose"], "visit_id": case["visit_id"], "customer": case["name"], "lang": case["lang"],
        "appliance": case["appliance"], "attempt": case["attempt"], "status": status, "result": s["result"], "reason": s["reason"],
        "human": s.get("human"), "resolved_by_human": s.get("by_human"),
        "transcript": transcript + turn.said, "statements": s["statements"], "readings": turn.readings,
        "extracted": {**s["details"], "wish": s["wish"], "last_understanding": s["understanding"]},
        "decisions": turn.history_decisions + turn.noted,
        "models": {"thinker": turn.settings.thinker_model, "talker": turn.settings.talker_model, "reader": turn.settings.jev_model},
        "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }  # fmt: skip


async def day_report(conn: AsyncConnection) -> dict:
    """Every customer of the day ends in exactly one group: 10 visits and 4 people waiting."""
    rows = await (
        await conn.execute(
            """
            SELECT v.id, c.name AS customer, v.status, coalesce(k.reason, s.reason, '') AS reason
            FROM visits v JOIN customers c ON c.id = v.customer_id JOIN day_status d ON d.label = 'tomorrow' AND v.booked_for = d.day
            LEFT JOIN cases k ON k.visit_id = v.id LEFT JOIN schedule s ON s.visit_id = v.id AND s.state = 'booked'
            WHERE v.source = 'booking'
            UNION ALL
            SELECT w.id, c.name, CASE w.status WHEN 'filled' THEN 'filled'
                     WHEN 'waiting' THEN CASE WHEN o.result = 'with_human' THEN 'unconfirmed' ELSE 'still_waiting' END END,
                   CASE WHEN w.status = 'filled' THEN k.reason WHEN o.result IS NULL THEN 'No slot opened that fits them'
                        WHEN o.result = 'day_closed' THEN 'The day closed before they answered' ELSE coalesce(k.reason, 'Offer still open') END
            FROM waiting_list w JOIN customers c ON c.id = w.customer_id
            LEFT JOIN LATERAL (SELECT f.* FROM offers f JOIN cases fk ON fk.id = f.case_id WHERE f.waiting_id = w.id
              ORDER BY f.result = 'accepted' DESC, f.result = 'with_human' DESC, fk.created_at DESC LIMIT 1) o ON true
            LEFT JOIN cases k ON k.id = o.case_id
            """
        )
    ).fetchall()
    groups = {"confirmed": 0, "moved": 0, "cancelled": 0, "filled": 0, "still_waiting": 0, "with_human": 0}
    listed = []
    for r in rows:
        group = "with_human" if r["status"] in ("unconfirmed", "booked") else r["status"]
        groups[group] += 1
        listed.append({"id": r["id"], "customer": r["customer"], "result": group, "reason": r["reason"]})
    return {**groups, "total": len(rows), "rows": listed}
