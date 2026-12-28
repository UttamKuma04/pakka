"""Tasks for people, blocked numbers, messages, the outbox, and the MongoDB record of each call."""

import logging

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from pakka.store import board

log = logging.getLogger("pakka.records")
OFFER_RINGS_FOR = 1800  # seconds a freed slot waits for the offer call to be answered


async def add_task(conn: AsyncConnection, case_id: str, kind: str, reason: str, quote: str | None, *, blocking: bool,
                   urgent: bool = False, do_not_phone: bool = False) -> None:  # fmt: skip
    """One task per case and kind. A second report is added to the first as a note, and can only make it stricter.
    If the first was already settled, the task opens again as new."""
    await conn.execute(
        """
        INSERT INTO human_tasks (case_id, kind, reason, quote, blocking, urgent, do_not_phone) VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (case_id, kind) DO UPDATE SET
          notes = CASE WHEN human_tasks.quote IS DISTINCT FROM excluded.quote
                       THEN human_tasks.notes || to_jsonb(coalesce(excluded.quote, excluded.reason)) ELSE human_tasks.notes END,
          blocking = excluded.blocking OR (human_tasks.blocking AND human_tasks.status = 'open'),
          urgent = human_tasks.urgent OR excluded.urgent, do_not_phone = human_tasks.do_not_phone OR excluded.do_not_phone,
          created_at = CASE human_tasks.status WHEN 'done' THEN now() ELSE human_tasks.created_at END, resolution = NULL, status = 'open'
        """,
        (case_id, kind, reason, quote, blocking, urgent, do_not_phone),
    )
    await conn.execute("UPDATE cases SET sent_to_human = true WHERE id = %s", (case_id,))
    await save_again(conn, case_id)


async def save_again(conn: AsyncConnection, case_id: str) -> None:
    """The tasks of a finished case changed, so its MongoDB record is written once more."""
    await conn.execute("UPDATE outbox SET done_at = NULL, tries = 0 WHERE kind = 'transcript' AND key = %s", (case_id,))


async def block_number(conn: AsyncConnection, case_id: str, quote: str) -> None:
    await conn.execute(
        """
        INSERT INTO do_not_call (phone, quote)
        SELECT c.phone, %s FROM cases k LEFT JOIN visits v ON v.id = k.visit_id LEFT JOIN waiting_list w ON w.id = k.waiting_id
        JOIN customers c ON c.id = coalesce(v.customer_id, w.customer_id) WHERE k.id = %s ON CONFLICT DO NOTHING
        """,
        (quote, case_id),
    )


async def promise_message(conn: AsyncConnection, case_id: str, purpose: str, text: str, lang: str, *, channel: str = "whatsapp",
                          buttons: list[dict] | None = None, wants: str | None = None) -> None:  # fmt: skip
    """One message per case and purpose, sent only if the caller's transaction is saved."""
    payload = {"case_id": case_id, "channel": channel, "text": text, "lang": lang, "buttons": buttons or [], "wants": wants}
    await promise(conn, "message", f"{case_id}:{purpose}", payload)


async def promise(conn: AsyncConnection, kind: str, key: str, payload: dict) -> None:
    """Write work to the outbox, in the caller's transaction. A newer transcript or decision replaces the older one.
    Everything else is done once, and a second promise does not even wait for the row, so it cannot deadlock with a worker."""
    again = "DO UPDATE SET payload = excluded.payload, done_at = NULL, tries = 0" if kind in ("transcript", "decision") else "DO NOTHING"
    await conn.execute(
        f"INSERT INTO outbox (kind, key, payload) VALUES (%s, %s, %s) ON CONFLICT (kind, key) {again}", (kind, key, Jsonb(payload))
    )


async def work_outbox(pool: AsyncConnectionPool, mongo, limit: int = 20) -> int:
    """Do what was promised. Safe to run twice and from two processes: each row is locked and marked done.

    Reviews wait for a model, so the background worker does those (engine.review_calls)."""
    done, failed = 0, []  # a failed row is left for the next round, the others go on
    for _ in range(limit):
        async with pool.connection() as conn, conn.transaction():
            row = await (
                await conn.execute(
                    "SELECT * FROM outbox WHERE done_at IS NULL AND kind <> 'review' AND id <> ALL (%s) ORDER BY kind = 'dispatch' DESC, id"
                    " LIMIT 1 FOR UPDATE SKIP LOCKED",
                    (failed,),
                )
            ).fetchone()
            if row is None:
                break
            try:
                async with conn.transaction():
                    do = {"transcript": _save_call, "decision": _save_decision, "dispatch": _offer_slot, "message": _send_message}
                    await do[row["kind"]](conn, mongo, row)
                    await conn.execute("UPDATE outbox SET done_at = now() WHERE id = %s", (row["id"],))
                done += 1
            except Exception:
                log.warning("outbox row %s (%s) failed, will retry", row["id"], row["kind"], exc_info=True)
                await conn.execute("UPDATE outbox SET tries = tries + 1 WHERE id = %s", (row["id"],))
                failed.append(row["id"])
    return done


async def _save_call(conn: AsyncConnection, mongo, row: dict) -> None:
    tasks = await conn.execute(
        "SELECT kind, reason, quote, urgent, blocking, status, resolution FROM human_tasks WHERE case_id = %s ORDER BY id", (row["key"],)
    )
    found = await tasks.fetchall()
    sent = await conn.execute(
        "SELECT channel, sender, text, status, answer, at FROM messages WHERE case_id = %s ORDER BY at", (row["key"],)
    )
    labels = await conn.execute(
        "SELECT why, mood, unsure, repeated, wants_person, model, corrected FROM dispositions WHERE case_id = %s", (row["key"],)
    )
    record = row["payload"] | {
        "sent_to_human": bool(found), "tasks": found, "messages": await sent.fetchall(), "disposition": await labels.fetchone(),
    }  # fmt: skip
    await mongo.calls.replace_one({"_id": row["key"]}, record, upsert=True)


async def _save_decision(conn: AsyncConnection, mongo, row: dict) -> None:
    await mongo.decision_logs.replace_one({"_id": row["key"]}, row["payload"], upsert=True)


async def _send_message(conn: AsyncConnection, mongo, row: dict) -> None:
    """Simulated: the message goes to the customer's phone on the page. A real provider would be called here.

    "Do not call me" stops messages too, and it is checked at the last moment."""
    await conn.execute(
        """
        INSERT INTO messages (case_id, event_id, channel, sender, text, lang, buttons, wants, status)
        SELECT k.id, %(key)s, %(channel)s, 'pakka', %(text)s, %(lang)s, %(buttons)s, %(wants)s, 'sent'
        FROM cases k LEFT JOIN visits v ON v.id = k.visit_id LEFT JOIN waiting_list w ON w.id = k.waiting_id
        JOIN customers c ON c.id = coalesce(v.customer_id, w.customer_id)
        WHERE k.id = %(case_id)s AND NOT EXISTS (SELECT 1 FROM do_not_call n WHERE n.phone = c.phone)
        ON CONFLICT (event_id) DO NOTHING
        """,
        row["payload"] | {"key": row["key"], "buttons": Jsonb(row["payload"]["buttons"])},
    )


async def _offer_slot(conn: AsyncConnection, mongo, row: dict) -> None:
    """Hold a freed slot for one waiting customer and create their call. No answer or no: the next person."""
    freed = row["payload"]
    await lock_offers(conn)
    day = await board.day_of(conn, "tomorrow")
    entry = {"_id": row["key"], "slot": {"day": str(day), "window": freed["window"]}, "freed_by": freed["by"]}
    if await board.is_closed(conn):
        entry["decision"] = "Left open: the day is already closed"
    else:
        await board.lock_windows(conn, (day, freed["window"]))
        chosen = await board.next_waiting(conn, day, freed["window"])
        if chosen is None:
            busy = await board.next_waiting(conn, day, freed["window"], busy=True)
            on_a_call = [await board.next_waiting(conn, day, freed["window"], busy=b, calls_over=True) for b in (False, True)]
            why = "nobody left to ask"
            if busy:
                why = f"waiting for {busy[0]['name']}'s answer about another time"
            elif any(on_a_call):
                why = "a call about this time is not over yet"
            entry["decision"] = f"Left open: {why}"
            if busy or any(on_a_call):
                await conn.execute("UPDATE outbox SET payload = payload || '{\"waits\": true}' WHERE id = %s", (row["id"],))
        else:
            entry["decision"] = f"Offered to a waiting customer: {chosen[2]}"
            waiting, technician, why = chosen
            case_id = f"offer-{waiting['id']}-{row['id']}"
            await conn.execute("INSERT INTO cases (id, purpose, waiting_id) VALUES (%s, 'offer', %s)", (case_id, waiting["id"]))
            await conn.execute(
                "INSERT INTO offers (freed_key, waiting_id, case_id, day, window_start, technician_id, why)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (freed["key"], waiting["id"], case_id, day, freed["window"], technician, why),
            )
            slot = board.Slot("tomorrow", freed["window"], technician)
            if not await board.hold(conn, case_id, slot, waiting["appliance"], OFFER_RINGS_FOR):
                raise board.SlotGone
            entry["waiting_id"] = waiting["id"]
    left_open = entry["decision"] if entry["decision"].startswith("Left open") else None  # an older reason is out of date now
    await conn.execute(
        "UPDATE technician_windows SET open_reason = %s WHERE day = %s AND window_start = %s", (left_open, day, freed["window"])
    )
    await promise(conn, "decision", row["key"], entry)  # its own row, so offers go on while MongoDB is down


async def lock_offers(conn: AsyncConnection) -> None:
    """One at a time, so nobody is asked about two slots at once, and an answer is never missed while a slot is being offered.
    Always taken before any window is locked."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('offers'))")


async def look_again(conn: AsyncConnection) -> None:
    """A call has ended. The customer can be asked about another slot now, or a slot the call was holding is free again."""
    await conn.execute(
        "UPDATE outbox SET done_at = NULL, payload = payload - 'waits' WHERE kind = 'dispatch' AND payload ->> 'waits' = 'true'"
    )
