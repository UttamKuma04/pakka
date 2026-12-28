"""Takes one event for one case at a time, runs the graph, and keeps the promises made on the way."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg.types.json import Jsonb
from pymongo import AsyncMongoClient

from pakka.agents import decision
from pakka.agents.dialogue import DETAILS, live_menu
from pakka.agents.graph import build_graph
from pakka.agents.state import FRESH
from pakka.ai.phrases import find_danger, find_do_not_call
from pakka.contracts import MOOD, WHY, Brain, Event, Heard, Review
from pakka.lines import button, line
from pakka.room import tell_room
from pakka.settings import Settings
from pakka.store import board, db, read, records

log = logging.getLogger("pakka.engine")
RETRY_AFTER = "45 minutes"  # also how long an unanswered WhatsApp conversation stays open
SPOKEN = ("speech", "key", "location")
DAY_CLOSED, WENT_SILENT = decision.DAY_CLOSED, decision.WENT_SILENT  # why Pakka itself ended a call
LIKELY = 0.85  # a label this probable is worth a person's look

CASE = """
SELECT k.*, coalesce(v.appliance, w.appliance) AS appliance, c.name, c.lang, c.phone, c.area,
       o.window_start AS offer_window, o.technician_id AS offer_technician,
       EXISTS (SELECT 1 FROM do_not_call n WHERE n.phone = c.phone) AS blocked
FROM cases k LEFT JOIN visits v ON v.id = k.visit_id LEFT JOIN waiting_list w ON w.id = k.waiting_id
JOIN customers c ON c.id = coalesce(v.customer_id, w.customer_id) LEFT JOIN offers o ON o.case_id = k.id WHERE k.id = %s
"""

SILENT = f"""
SELECT id, attempt FROM cases WHERE status = 'live'
  AND last_event_at < now() - CASE channel WHEN 'call' THEN make_interval(secs => %s) ELSE interval '{RETRY_AFTER}' END
"""


class Refused(Exception):
    """The request makes sense but is not allowed now. The message is shown to the user."""


class Engine:
    def __init__(self, settings: Settings, brain_for) -> None:
        self.settings, self._brain_for = settings, brain_for
        self.pool = db.open_pool(settings.database_url)
        self._mongo = AsyncMongoClient(settings.mongo_url, serverSelectionTimeoutMS=2000)
        self.mongo = self._mongo[settings.mongo_db]
        self._running: set[asyncio.Task] = set()
        self._new_work = asyncio.Event()
        self._room = asyncio.Semaphore(6)  # each running event uses up to three of the pool's 20 connections

    async def open(self) -> None:
        await self.pool.open()
        if await db.make_tables(self.pool):
            log.warning("first start, or db/schema.sql changed: the tables and mock data are new")
            await db.reset(self.pool)
        saver = AsyncPostgresSaver(self.pool)
        await saver.setup()
        self.saver = saver
        self.brain: Brain = await self._brain_for(self.pool)
        self.graph = build_graph(self.pool, self.mongo, self.brain, self.settings, saver, self._publish)

    async def close(self) -> None:
        await self.pool.close()
        await self._mongo.close()

    async def reset(self) -> None:
        """Fresh mock data for the demo and for every test case. Turns that are still running finish first."""
        if self._running:
            await asyncio.wait(set(self._running), timeout=15)
        async with self.pool.connection() as conn:
            for row in await (await conn.execute("SELECT id FROM cases")).fetchall():
                await self.saver.adelete_thread(row["id"])
            await self.saver.adelete_thread("day")
        await db.reset(self.pool)
        try:
            await self.mongo.calls.delete_many({})
            await self.mongo.decision_logs.delete_many({})
        except Exception:  # noqa: BLE001 - calls must work without MongoDB
            log.warning("MongoDB is not reachable, old call records were not cleared")

    # --- calls ------------------------------------------------------------------------------------------

    async def new_call(self, visit_id: str) -> str:
        """The case for a visit's reminder call. Asking twice gives the same case, so nobody is called twice."""
        async with self.pool.connection() as conn:
            if await board.is_closed(conn):
                raise Refused("The day is closed. No new calls today.")
            if not await (await conn.execute("SELECT 1 FROM visits WHERE id = %s AND source = 'booking'", (visit_id,))).fetchone():
                raise KeyError(visit_id)
            await conn.execute(
                "INSERT INTO cases (id, purpose, visit_id) VALUES (%s, 'reminder', %s) ON CONFLICT DO NOTHING",
                (f"call-{visit_id}", visit_id),
            )
        return f"call-{visit_id}"

    async def count_turn(self, case_id: str, event: Event) -> None:
        """A daily cap on spoken turns, because only those cost money. Danger, "do not call me", and words after a person took over
        or the call was finished need no model."""
        if event.type != "speech" or find_danger(event.value) or find_do_not_call(event.value, event.channel):
            return
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT count(*) AS n, (SELECT status IN ('paused', 'finished') FROM cases WHERE id = %s) AS no_model"
                    " FROM call_responses WHERE type = 'speech' AND at > now() - interval '1 day'",
                    (case_id,),
                )
            ).fetchone()
        if not row["no_model"] and row["n"] >= self.settings.daily_turn_cap:
            raise Refused("The demo has reached today's limit for spoken turns. The keypad still works.")

    async def handle(self, case_id: str, event: Event, *, internal: bool = False) -> AsyncIterator[dict]:
        """Run one event to the end even if the listener goes away, and yield each line as it is ready."""
        queue: asyncio.Queue = asyncio.Queue()

        async def run() -> None:
            try:
                await self._handle(case_id, event, internal, queue.put_nowait)
                queue.put_nowait(None)
            except BaseException as error:  # noqa: BLE001 - passed on to whoever is listening
                queue.put_nowait(error)

        task = asyncio.create_task(run())
        self._running.add(task)
        task.add_done_callback(self._running.discard)
        while (item := await queue.get()) is not None:
            if isinstance(item, BaseException):
                raise item
            yield item

    async def send(self, case_id: str, event: Event, *, internal: bool = False) -> dict:
        """The same, collected into one answer."""
        says, done = [], {}
        async for item in self.handle(case_id, event, internal=internal):
            says.append(item["say"]) if "say" in item else done.update(item["done"])
        return {"says": says, **done}

    async def _handle(self, case_id: str, event: Event, internal: bool, emit) -> None:
        async with self._alone(case_id):
            reply = await self._once(case_id, event, internal, emit)
        emit({"done": reply})

    @asynccontextmanager
    async def _alone(self, case_id: str) -> AsyncIterator[None]:
        """One event at a time per case, even with several API processes."""
        async with self._room, self.pool.connection() as conn:
            await conn.execute("SELECT pg_advisory_lock(hashtext(%s))", (case_id,))
            try:
                yield
            finally:
                await conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (case_id,))

    async def _once(self, case_id: str, event: Event, internal: bool, emit) -> dict:
        says: list[dict] = []

        def speak(item: dict) -> None:
            says.append(item["say"])
            emit(item)

        async with self.pool.connection() as conn:
            case = await self._case(conn, case_id)
            if internal:  # Pakka wants to end this call, but it may have changed since we decided that
                if not await self._still_due(conn, case, event):
                    return {"ended": True, "view": await self.view(case_id)}
                if event.value == DAY_CLOSED:
                    event = event.model_copy(update={"type": "hangup" if case["status"] == "live" else "no_answer"})
            seen = await (
                await conn.execute(
                    "SELECT case_id, reply, EXISTS (SELECT 1 FROM call_responses n WHERE n.case_id = r.case_id AND n.at > r.at) AS moved_on"
                    " FROM call_responses r WHERE event_id = %s",
                    (event.event_id,),
                )
            ).fetchone()
            if seen and seen["case_id"] != case_id:
                raise Refused("This event belongs to another call.")
            if seen and seen["reply"]:  # a repeat: same answer, nothing changes
                for say in seen["reply"]["says"]:
                    emit({"say": say})
                return {"ended": seen["reply"]["ended"], "view": await self.view(case_id)}
            if case["status"] == "ready":
                await self.saver.adelete_thread(case_id)  # a new call never starts with an old conversation
            state = await self.graph.aget_state(self._thread(case_id))
            before = state.values or FRESH
            crashed = seen and (before.get("event") or {}).get("event_id") == event.event_id
            closed = case["status"] in ("paused", "finished") and not crashed
            if seen and seen["moved_on"] and not crashed and not internal and await self._is_past(case_id, event, closed):
                return await self._too_late(conn, case_id, event)
            if not crashed:
                if not internal and case["status"] in ("ready", "retry"):
                    await self._allow_call(conn, case, event)
                await self._save_first(conn, case, event, seen is not None, closed)
                if not closed:
                    case |= await self._go_live(conn, case, event)

        if crashed:
            await self._finish_turn(state, case, event, speak)
        elif closed:
            await self._late(case, event, speak)
        else:
            facts = await self._facts(case)
            given = {"event": event.model_dump() | {"turn": await self._turn(case_id)}, "case": facts}
            config = self._thread(case_id, case, event)
            if not state.values:
                given = {**FRESH, **given}
                if case["purpose"] == "offer":
                    given["offer"] = {"day": "tomorrow", "window": case["offer_window"], "technician": case["offer_technician"]}
            async for item in self.graph.astream(given, config, stream_mode="custom"):
                speak(item)
            await self._after(case, event)

        await self._write_messages(case, event, says, closed)
        view = await self.view(case_id)
        reply = {"says": says, "ended": view["ended"]}
        reading = next((r for r in view["readings"] if r["turn"] == view["turn"]), None) if event.type == "speech" and not closed else None
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE call_responses SET reply = %s, meaning = coalesce(meaning, %s), read_by = %s, read_ms = %s, sure = %s"
                " WHERE event_id = %s",
                (Jsonb(reply), None if closed or crashed else _meaning(event, before, reading), *_reader(reading), event.event_id),
            )
        if (internal or event.type == "takeover" or event.channel == "whatsapp") and case["channel"] == "call" and not closed:
            self._tell_room(case["room"], says, view)
        return {"ended": view["ended"], "view": view}

    async def _still_due(self, conn, case: dict, event: Event) -> bool:
        """Asked again under the case's lock: a person may have taken over since, or the customer may be talking again."""
        if case["status"] in ("paused", "finished"):
            return False
        if event.value == decision.BLOCKED:
            return case["status"] == "ready"
        if event.value != WENT_SILENT:
            return True
        again = await conn.execute(f"{SILENT} AND id = %s", (self.settings.silent_after_seconds, case["id"]))
        return await again.fetchone() is not None

    async def _is_past(self, case_id: str, event: Event, closed: bool) -> bool:
        """An event is delivered again after newer ones. Words that nobody acted on are still worth hearing. A key is not:
        its menu may be gone."""
        async for step in self.graph.aget_state_history(self._thread(case_id)):
            if (step.values.get("event") or {}).get("event_id") == event.event_id:
                return True  # the graph took it, only its answer was not saved
        return not closed and event.type not in ("speech", "location")

    async def _too_late(self, conn, case_id: str, event: Event) -> dict:
        """An old event that must not run now: "1" may answer another question by this time."""
        view = await self.view(case_id)
        await conn.execute(
            "UPDATE call_responses SET reply = %s WHERE event_id = %s", (Jsonb({"says": [], "ended": view["ended"]}), event.event_id)
        )
        return {"ended": view["ended"], "view": view}

    async def _turn(self, case_id: str) -> int:
        async with self.pool.connection() as conn:
            row = await (await conn.execute("SELECT count(*) AS n FROM call_responses WHERE case_id = %s", (case_id,))).fetchone()
        return row["n"]

    async def _write_messages(self, case: dict, event: Event, says: list[dict], closed: bool) -> None:
        """In WhatsApp a turn's lines become one message with buttons. In a call, a location request ends once we have the place."""
        state = (await self.graph.aget_state(self._thread(case["id"]))).values or FRESH
        async with self.pool.connection() as conn:
            person = (await self._case(conn, case["id"]))["with_person"]  # they may still ask for the place
            if (state["ended"] and not person) or state["details"].get("landmark"):
                await conn.execute(
                    "UPDATE messages SET status = 'replaced' WHERE case_id = %s AND status = 'sent' AND wants = 'location'", (case["id"],)
                )
            if not says or event.channel != "whatsapp" or not (closed or case["channel"] == "whatsapp"):
                return
            if closed and case["blocked"] and not find_danger(event.value):  # safety advice is the only answer they still get
                return
            # A question about the problem or the place is answered in words. "Yes, come" under it would only confuse.
            menu = (
                []
                if closed or state["ended"] or state["awaiting"] in DETAILS
                else [button(key, label, case["lang"]) for key, label in live_menu(state)]
            )
            async with conn.transaction():
                new = await conn.execute(
                    "INSERT INTO messages (case_id, event_id, channel, sender, text, lang, buttons, wants, spoken, status)"
                    " VALUES (%s, %s, 'whatsapp', 'pakka', %s, %s, %s, %s, %s, 'sent') ON CONFLICT (event_id) DO NOTHING RETURNING id",
                    (case["id"], f"{event.event_id}:reply", "\n".join(s["text"] for s in says), case["lang"], Jsonb(menu),
                     "location" if state["awaiting"] == "landmark" and not closed else None, not closed),
                )  # fmt: skip
                if (row := await new.fetchone()) and not closed:  # only the newest question can be answered
                    await conn.execute(
                        "UPDATE messages SET status = 'replaced' WHERE case_id = %s AND status = 'sent' AND sender = 'pakka' AND id < %s",
                        (case["id"], row["id"]),
                    )

    def _tell_room(self, room: str | None, says: list[dict], view: dict) -> None:
        """Something happened outside the phone line. If a voice is talking to this customer, it says so."""
        if not room:
            return
        told = {"says": says, "ended": view["ended"], "held": view["with_person"]}
        task = asyncio.create_task(tell_room(self.settings, room, told))
        self._running.add(task)
        task.add_done_callback(self._running.discard)

    async def _finish_turn(self, state, case: dict, event: Event, speak) -> None:
        """We stopped after this event was handled, but before its answer was saved. Never act on it a second time."""
        spoken = []
        for t in reversed(state.values.get("transcript", [])):
            if t["who"] != "pakka":
                break
            spoken.insert(0, t)
        for t in spoken:
            speak({"say": {"text": t["text"], "by": t["by"], "lang": case["lang"]}})
        if state.next and state.next != ("human_desk",):
            async for item in self.graph.astream(None, self._thread(case["id"], case, event), stream_mode="custom"):
                speak(item)
        await self._after(case, event)

    async def _case(self, conn, case_id: str) -> dict:
        case = await (await conn.execute(CASE, (case_id,))).fetchone()
        if case is None:
            raise KeyError(case_id)
        return case

    async def _allow_call(self, conn, case: dict, event: Event) -> None:
        if case["status"] == "retry" and event.channel == "whatsapp":
            return  # answering our message after a missed call is not a new call
        if await board.is_closed(conn):
            raise Refused("The day is closed. No new calls today.")
        if case["blocked"]:
            raise Refused("This customer asked us not to call. Please do not phone.")
        if event.type not in ("start", "no_answer"):
            raise Refused("The call has not started yet.")

    async def _save_first(self, conn, case: dict, event: Event, again: bool, closed: bool) -> None:
        """Save what was heard, any danger and any 'do not call me' before anything else can go wrong."""
        if event.type == "takeover" and (closed or case["channel"] != "call"):
            raise Refused("You can only take over a call that is going on.")
        in_a_room = case["status"] == "live" and case["channel"] == "call" and case["room"]
        if event.type == "start" and event.room and in_a_room and event.room != case["room"]:  # two voices would talk over each other
            raise Refused("This call already has a voice.")
        if again:
            return
        async with conn.transaction():
            if event.channel == "whatsapp":
                text = await self._use_button(conn, case, event)
            else:
                text = f"[pressed {event.value}]" if event.type == "key" else event.value
            await conn.execute(
                "INSERT INTO call_responses (event_id, case_id, attempt, type, value, channel) VALUES (%s, %s, %s, %s, %s, %s)",
                (event.event_id, case["id"], case["attempt"], event.type, event.value, event.channel),
            )
            if event.type in SPOKEN and (event.channel == "whatsapp" or closed):  # the graph's transcript has the rest
                await self._keep_message(conn, case, event.event_id, event.channel, "customer", text, spoken=not closed)
            if event.type != "speech":
                return
            if find_danger(event.value):
                await records.add_task(conn, case["id"], "danger", "Possible danger at the customer's home. Call now.", event.value,
                                       blocking=False, urgent=True)  # fmt: skip
                if closed:  # in an open call the graph sends it
                    await records.promise_message(conn, case["id"], "safety", line("safety", case["lang"]), case["lang"], channel="sms")
            if quote := find_do_not_call(event.value, event.channel):
                await records.block_number(conn, case["id"], quote)
                await records.add_task(conn, case["id"], "do_not_call", "Asked us not to call. Visit is not cancelled.", event.value,
                                       blocking=False, do_not_phone=True)  # fmt: skip

    async def _use_button(self, conn, case: dict, event: Event) -> str:
        """What the customer sees they answered. An old button never counts: its question may have changed since."""
        if event.type == "location":
            await conn.execute(
                "UPDATE messages SET status = 'answered', answer = 'location' WHERE case_id = %s AND status = 'sent' AND wants = 'location'",
                (case["id"],),
            )
        if event.type != "key":
            return event.value
        asked = await (
            await conn.execute("SELECT status, buttons FROM messages WHERE id = %s AND case_id = %s", (event.message_id, case["id"]))
        ).fetchone()
        label = next((b["label"] for b in asked["buttons"] if b["value"] == event.value), None) if asked else None
        if label is None:
            raise Refused("That button is not in this message.")
        if asked["status"] != "sent":
            raise Refused("This message is already answered, or a newer one has replaced it.")
        await conn.execute("UPDATE messages SET status = 'answered', answer = %s WHERE id = %s", (event.value, event.message_id))
        return label

    async def _keep_message(self, conn, case: dict, event_id: str, channel: str, sender: str, text: str, *, spoken: bool = False) -> bool:
        kept = await conn.execute(
            "INSERT INTO messages (case_id, event_id, channel, sender, text, lang, spoken, status)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING",
            (case["id"], event_id, channel, sender, text, case["lang"], spoken, "received" if sender == "customer" else "sent"),
        )
        return bool(kept.rowcount)

    async def _go_live(self, conn, case: dict, event: Event) -> dict:
        """A start or an unanswered ring is a new phone attempt. An answer to our message after a missed call moves to WhatsApp,
        and the conversation stays there while a second ring goes unanswered."""
        phoned = event.type in ("start", "no_answer") and event.value not in decision.NOT_A_NO
        answers_message = case["status"] == "retry" and event.type != "no_answer"
        in_whatsapp = event.type != "start" and (case["channel"] == "whatsapp" or answers_message)
        now = {
            "channel": "whatsapp" if in_whatsapp else "call",
            "attempt": case["attempt"] + (phoned and (case["status"] == "retry" or case["channel"] == "whatsapp")),
            "room": event.room or (case["room"] if case["status"] == "live" else None),
        }
        await conn.execute(
            "UPDATE cases SET status = 'live', attempt = %s, channel = %s, room = %s, last_event_at = now() WHERE id = %s",
            (now["attempt"], now["channel"], now["room"], case["id"]),
        )
        if phoned:
            await conn.execute(
                "INSERT INTO call_attempts (case_id, attempt) VALUES (%s, %s) ON CONFLICT DO NOTHING", (case["id"], now["attempt"])
            )
        if event.type == "start":  # we are talking now, so the buttons of an earlier message stop working
            await conn.execute(
                "UPDATE messages SET status = 'replaced' WHERE case_id = %s AND status = 'sent' AND buttons <> '[]'", (case["id"],)
            )
        await conn.execute("UPDATE call_responses SET attempt = %s WHERE event_id = %s", (now["attempt"], event.event_id))
        await board.renew_holds(conn, case["id"], self.settings.hold_seconds)
        return now

    async def _late(self, case: dict, event: Event, speak) -> None:
        """The case is with a person or finished. New words reach the person; the paused graph is not touched."""
        if event.type == "hangup" and case["with_person"]:
            async with self.pool.connection() as conn:
                await self._put_down(conn, case["id"])
        if event.type not in SPOKEN:
            return
        wrote = event.channel == "whatsapp"
        async with self.pool.connection() as conn, conn.transaction():
            placed = None
            if event.type == "location":  # a person is not needed to save an address
                placed = await conn.execute(
                    "UPDATE visits SET landmark = %s, version = version + 1 WHERE id = %s",
                    (event.value, case["visit_id"] or case["waiting_id"]),
                )
            if not case["with_person"]:  # otherwise that person reads the words on their screen and answers
                if event.type == "speech" and find_danger(event.value):
                    answer = "safety"  # its task and its SMS were saved before we came here
                elif event.type == "speech" and find_do_not_call(event.value, event.channel):
                    answer = "do_not_call"
                elif placed and placed.rowcount:
                    answer = "got_location"
                else:
                    answer = "closed"
                    await self._tell_person(conn, case, event, wrote)
                text = line(answer, case["lang"], written=wrote)
                if not wrote:
                    await self._keep_message(conn, case, f"{event.event_id}:reply", "call", "pakka", text)
                speak({"say": {"text": text, "by": "code", "lang": case["lang"]}})
        await records.work_outbox(self.pool, self.mongo)

    async def _tell_person(self, conn, case: dict, event: Event, wrote: bool) -> None:
        """Late words become a note on the open task, or a task of their own."""
        saved = await (await conn.execute("SELECT text FROM messages WHERE event_id = %s", (event.event_id,))).fetchone()
        text = saved["text"] if saved else event.value  # for a tap, the words on the button
        note = f"Later, {'in WhatsApp' if wrote else 'on the phone'}: {text}"
        known = await conn.execute(
            "SELECT 1 FROM human_tasks WHERE case_id = %s AND status = 'open' AND (kind = 'late' AND quote = %s OR notes ? %s)",
            (case["id"], text, note),
        )
        if await known.fetchone():
            return  # delivered twice
        told = await conn.execute(
            "UPDATE human_tasks SET notes = notes || to_jsonb(%s::text) WHERE id = (SELECT id FROM human_tasks"
            " WHERE case_id = %s AND status = 'open' ORDER BY blocking DESC, id LIMIT 1)",
            (note, case["id"]),
        )
        if not told.rowcount:
            why = "Wrote in WhatsApp after the call" if wrote else "Said something after the call was finished"
            await records.add_task(conn, case["id"], "late", why, text, blocking=False)

    async def _put_down(self, conn, case_id: str) -> None:
        """The call that a person took over is over, so now it can be labelled as a whole."""
        await conn.execute("UPDATE cases SET with_person = false WHERE id = %s", (case_id,))
        await conn.execute(
            "UPDATE messages SET status = 'replaced' WHERE case_id = %s AND status = 'sent' AND wants = 'location'", (case_id,)
        )
        await decision.close_attempt(conn, case_id, "answered")
        await records.promise(conn, "review", case_id, {})

    async def _facts(self, case: dict) -> dict:
        async with self.pool.connection() as conn:
            row = await board.booked_row(conn, case["visit_id"]) if case["visit_id"] else None
        slot = {"day": row["label"], "window": row["window_start"], "technician": row["technician_id"]} if row else None
        keep = ("id", "purpose", "visit_id", "waiting_id", "attempt", "appliance", "name", "lang", "channel")
        return {**{k: case[k] for k in keep}, "slot": slot}

    async def _after(self, case: dict, event: Event) -> None:
        if event.type == "no_answer":
            async with self.pool.connection() as conn:
                await conn.execute(
                    f"UPDATE cases SET status = 'retry', room = NULL, retry_at = now() + interval '{RETRY_AFTER}'"
                    " WHERE id = %s AND status = 'live' AND channel = 'call'",
                    (case["id"],),
                )
                await decision.close_attempt(conn, case["id"], event.value or "no answer")
        await records.work_outbox(self.pool, self.mongo)
        self._new_work.set()

    def _thread(self, case_id: str, case: dict | None = None, event: Event | None = None) -> dict:
        """One LangGraph thread per case. The metadata makes a whole call easy to find in LangSmith."""
        about = {"case_id": case_id, "session_id": case_id}
        if case:
            about |= {"purpose": case["purpose"], "lang": case["lang"]}
        return {"configurable": {"thread_id": case_id}, "metadata": about, "run_name": f"{case_id} {event.type if event else ''}".strip()}

    # --- people -----------------------------------------------------------------------------------------

    async def say(self, case_id: str, event_id: str, text: str) -> None:
        """A person took over the call and types; the voice reads it out."""
        async with self._alone(case_id):
            async with self.pool.connection() as conn:
                case = await self._case(conn, case_id)
                if not case["with_person"]:
                    raise Refused("Take over the call first.")
                new = await self._keep_message(conn, case, event_id, "call", "person", text)
            if new:
                by_person = {"text": text, "by": "person", "lang": case["lang"]}
                self._tell_room(case["room"], [by_person], await self.view(case_id))

    async def correct(self, case_id: str, field: str, value: str) -> None:
        """A person's label, kept beside the model's."""
        if value not in {"why": WHY, "mood": MOOD}.get(field, ()):
            raise Refused("That is not one of the choices.")
        async with self.pool.connection() as conn, conn.transaction():
            done = await conn.execute(
                "UPDATE dispositions SET corrected = corrected || %s WHERE case_id = %s", (Jsonb({field: value}), case_id)
            )
            if not done.rowcount:
                raise Refused("This call has not been read yet.")
            await records.save_again(conn, case_id)
        self._new_work.set()

    async def resolve(self, task_id: int, action: str, note: str = "", day: str | None = None, window: int | None = None) -> str:
        """A person decides. Blocking tasks wake the paused graph; the others are just ticked off."""
        async with self.pool.connection() as conn:
            task = await (await conn.execute("SELECT * FROM human_tasks WHERE id = %s", (task_id,))).fetchone()
            if task is None:
                raise KeyError(task_id)
            if task["status"] == "done":
                raise Refused("Somebody already finished this task.")
            case = await self._case(conn, task["case_id"])
            if not task["blocking"] or case["status"] != "paused":
                if action != "done":
                    raise Refused("This task does not change the visit. Mark it done.")
                await conn.execute(
                    "UPDATE human_tasks SET status = 'done', resolution = %s WHERE id = %s", (f"done {note}".strip(), task_id)
                )
                await records.save_again(conn, case["id"])
                return case["id"]
        async with self._alone(case["id"]):
            async with self.pool.connection() as conn:  # look again: somebody else may have been first
                case = await self._case(conn, case["id"])
            if case["status"] != "paused":
                raise Refused("Somebody already finished this task.")
            if action == "done":
                raise Refused("This task decides the visit. Choose keep, a new time, or free the slot.")
            slot = await self._slot_for(case, action, day, window)
            thread = self._thread(case["id"], case)
            if (await self.graph.aget_state(thread)).next != ("human_desk",):
                # An earlier decision, or the hand-over itself, was cut off by a crash. Go back to waiting for a person.
                await self.graph.aupdate_state(thread, {"by_human": None}, as_node="hand_over")
                await self.graph.ainvoke(None, thread)
            await self.graph.ainvoke(Command(resume={"action": action, "note": note, "slot": slot}), thread)
            async with self.pool.connection() as conn:
                if (await self._case(conn, case["id"]))["status"] != "finished":
                    raise Refused("That time can no longer be given. Please choose something else.")
                if case["with_person"]:
                    await self._put_down(conn, case["id"])
                    bye = line("goodbye", case["lang"])
                    if await self._keep_message(conn, case, f"{case['id']}:goodbye", "call", "pakka", bye):
                        self._tell_room(case["room"], [{"text": bye, "by": "code", "lang": case["lang"]}], await self.view(case["id"]))
        await records.work_outbox(self.pool, self.mongo)
        self._new_work.set()
        async with self.pool.connection() as conn:
            if await board.is_closed(conn):
                await self._publish()  # a late decision updates the published schedule
        return case["id"]

    async def _slot_for(self, case: dict, action: str, day: str | None, window: int | None) -> dict | None:
        """The slot a person chose, taken before the graph wakes up, so a lost race changes nothing."""
        if case["purpose"] == "offer":
            if action == "move":
                raise Refused("A waiting customer can only get the offered slot. Choose keep, or free it.")
            if action != "keep":
                return None
            day, window = "tomorrow", case["offer_window"]
        elif action != "move":
            return None
        if day is None or window is None:
            raise Refused("Choose the new time first.")
        async with self.pool.connection() as conn:
            slot = await board.take(conn, case["id"], day, window, case["appliance"], swap=case["purpose"] == "offer")
        if slot is None:
            raise Refused("That time is not free any more.")
        return slot.as_dict()

    # --- the end of the day -------------------------------------------------------------------------------

    async def close_day(self) -> dict:
        """Stop new calls, finish the live ones, send the unreached to a person, then publish."""
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE day_status SET closed_at = coalesce(closed_at, now()) WHERE label = 'tomorrow'")
            await conn.execute(
                "INSERT INTO cases (id, purpose, visit_id) SELECT 'call-' || v.id, 'reminder', v.id FROM visits v"
                " JOIN day_status d ON d.label = 'tomorrow' AND d.day = v.booked_for WHERE source = 'booking' ON CONFLICT DO NOTHING"
            )
        for _ in range(3):  # an offer made while we were closing is caught in the next round
            async with self.pool.connection() as conn:
                open_cases = await (await conn.execute("SELECT * FROM cases WHERE status IN ('ready', 'live', 'retry')")).fetchall()
            for case in open_cases:
                try:
                    await self.send(case["id"], Event(event_id=f"close-{case['id']}", type="hangup", value=DAY_CLOSED), internal=True)
                except Exception:  # one broken case must not stop the others or the report; its customer counts as with a person
                    log.exception("could not close %s", case["id"])
        async with self.pool.connection() as conn:
            await conn.execute(  # a person may still be talking to somebody about their time
                "DELETE FROM schedule WHERE state = 'held' AND case_id NOT IN (SELECT id FROM cases WHERE status = 'paused')"
            )
        await self.graph.ainvoke(
            {**FRESH, "event": {"type": "close_day"}}, {"configurable": {"thread_id": "day"}, "run_name": "close the day"}
        )
        return await self._publish()

    async def _publish(self) -> dict:
        async with self.pool.connection() as conn:
            report = await decision.day_report(conn)
            await conn.execute("UPDATE day_status SET report = %s WHERE label = 'tomorrow'", (Jsonb(report),))
        return report

    async def play_the_rest(self) -> int:
        """Simulated, no AI: every customer who was not called yet presses 1 and hangs up."""
        async with self.pool.connection() as conn:
            if await board.is_closed(conn):
                raise Refused("The day is closed.")
            rows = await (
                await conn.execute(
                    "SELECT v.id FROM visits v JOIN day_status d ON d.label = 'tomorrow' AND d.day = v.booked_for"
                    " LEFT JOIN cases k ON k.visit_id = v.id WHERE v.source = 'booking' AND coalesce(k.status, 'ready') = 'ready'"
                )
            ).fetchall()
        for row in rows:
            case_id = await self.new_call(row["id"])
            for n, (kind, value) in enumerate([("start", ""), ("key", "1"), ("hangup", "")]):
                await self.send(case_id, Event(event_id=f"play-{case_id}-{n}", type=kind, value=value))
        return len(rows)

    # --- background -------------------------------------------------------------------------------------

    async def work(self) -> None:
        """Finish promised work after a crash or a MongoDB outage, and close calls that went silent."""
        while True:
            self._new_work.clear()
            try:
                await records.work_outbox(self.pool, self.mongo)
                await self.end_blocked_offers()
                await self.review_calls()
                async with self.pool.connection() as conn:
                    silent = await (await conn.execute(SILENT, (self.settings.silent_after_seconds,))).fetchall()
                for case in silent:
                    event = Event(event_id=f"silent-{case['id']}-{case['attempt']}", type="hangup", value=WENT_SILENT)
                    try:
                        await self.send(case["id"], event, internal=True)
                    except Exception:
                        log.exception("could not close the silent call %s", case["id"])
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("background work failed, will try again")
            with suppress(TimeoutError):
                await asyncio.wait_for(self._new_work.wait(), 5)

    async def end_blocked_offers(self) -> None:
        """Somebody who asked us not to call is not rung about a freed slot, so it goes to the next person."""
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT k.id FROM cases k JOIN waiting_list w ON w.id = k.waiting_id JOIN customers c ON c.id = w.customer_id"
                    " JOIN do_not_call n ON n.phone = c.phone WHERE k.status = 'ready'"
                )
            ).fetchall()
        for row in rows:
            event = Event(event_id=f"blocked-{row['id']}", type="no_answer", value=decision.BLOCKED)
            try:
                await self.send(row["id"], event, internal=True)
            except Exception:
                log.exception("could not end the offer %s", row["id"])

    async def review_calls(self) -> None:
        """Label the calls that just finished: why, how they sounded, what a person should look at. The schedule is never touched."""
        async with self.pool.connection() as conn:
            due = await (
                await conn.execute(
                    "SELECT id, key FROM outbox WHERE kind = 'review' AND done_at IS NULL"
                    " AND created_at + tries * tries * interval '20 seconds' <= now() ORDER BY id LIMIT 5"
                )
            ).fetchall()
        await asyncio.gather(*(self._review(row["id"], row["key"]) for row in due))
        if due:
            await records.work_outbox(self.pool, self.mongo)

    async def _review(self, outbox_id: int, case_id: str) -> None:
        state = (await self.graph.aget_state(self._thread(case_id))).values or FRESH
        async with self.pool.connection() as conn:
            said = await read.whole_call(conn, case_id, state)  # with what a person said after taking over
        in_words = any(t["by"] in ("speech", "text") for t in said)
        nothing_said = Review(why="not_said", mood="not_clear", unsure=0, repeated=0, wants_person=0)
        heard = [Heard(who="customer" if t["who"] == "customer" else "pakka", text=t["text"]) for t in said]
        found = await self.brain.review(heard) if in_words else nothing_said
        async with self.pool.connection() as conn, conn.transaction():
            due = await conn.execute("SELECT 1 FROM outbox WHERE id = %s AND done_at IS NULL FOR UPDATE", (outbox_id,))
            if await due.fetchone() is None:
                return  # the day was reset while the model was reading
            if found is None:
                await conn.execute("UPDATE outbox SET tries = tries + 1 WHERE id = %s", (outbox_id,))
                return
            case = await self._case(conn, case_id)
            await conn.execute(
                "INSERT INTO dispositions (case_id, why, mood, unsure, repeated, wants_person, model) VALUES (%s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (case_id) DO NOTHING",
                (case_id, *found.model_dump().values(), self.settings.jev_model if in_words else "none"),
            )
            had_person = bool(state["human"])  # somebody handles this call already, or has settled it
            if found.wants_person >= LIKELY and not had_person:
                await records.add_task(conn, case_id, "wants_person", "Asked to talk to a person", None, blocking=False,
                                       do_not_phone=case["blocked"])  # fmt: skip
            if found.unsure >= LIKELY and not had_person and case["result"] in ("confirmed", "moved", "filled"):
                await records.add_task(conn, case_id, "unsure", "Sounded unsure about being home. Check before the technician leaves.",
                                       None, blocking=False, do_not_phone=case["blocked"])  # fmt: skip
            await records.save_again(conn, case_id)
            await conn.execute("UPDATE outbox SET done_at = now() WHERE id = %s", (outbox_id,))

    # --- reading ----------------------------------------------------------------------------------------

    async def view(self, case_id: str) -> dict:
        async with self.pool.connection() as conn:
            case = await self._case(conn, case_id)
            state = (await self.graph.aget_state(self._thread(case_id))).values or FRESH
            if case["status"] == "ready":  # whatever is saved under this name belongs to an older day
                state = FRESH
            return await read.case_view(conn, case, state)


def _meaning(event: Event, before: dict, reading: dict | None) -> str | None:
    """What a saved response meant at that moment. The same digit means different things on different menus."""
    if event.type == "key":
        return next((label.lower() for key, label in live_menu(before) if key == event.value), "wrong_key")
    if reading and reading["read"]:
        return next((reading["read"][k] for k in ("visit_intent", "answer") if reading["read"].get(k, "none") != "none"), None)
    return "no answer" if event.type == "no_answer" else None


def _reader(reading: dict | None) -> tuple:
    return (reading["by"], reading["ms"], reading["sure"]) if reading else (None, None, None)


def as_line(item: dict) -> str:
    return json.dumps(item, ensure_ascii=False, default=str) + "\n"
