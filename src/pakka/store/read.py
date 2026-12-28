"""Read-only views for the page: the board, the calls, one call, and the queries shown under "How it decides"."""

from datetime import UTC

from pymongo.errors import PyMongoError

from pakka.agents.dialogue import live_menu
from pakka.contracts import WINDOWS
from pakka.lines import slot_words
from pakka.settings import ROOT
from pakka.store.board import order_waiting
from pakka.store.db import IST

# Who the case is about, whether it is a reminder or an offer.
CUSTOMER = """LEFT JOIN visits v ON v.id = k.visit_id LEFT JOIN waiting_list w ON w.id = k.waiting_id
  JOIN customers c ON c.id = coalesce(v.customer_id, w.customer_id)"""
TASKS = f"""
SELECT h.id, h.case_id, h.kind, h.reason, h.quote, h.urgent, h.blocking, h.notes, h.status, h.resolution, h.created_at,
       h.do_not_phone OR EXISTS (SELECT 1 FROM do_not_call n WHERE n.phone = c.phone) AS do_not_phone, c.name AS customer, k.purpose,
       (SELECT jsonb_build_object('day', d.label, 'window', s.window_start) FROM schedule s JOIN day_status d USING (day)
        WHERE s.case_id = h.case_id AND s.state = 'accepted') AS accepted,
       (SELECT jsonb_build_object('day', d.label, 'window', s.window_start) FROM schedule s JOIN day_status d USING (day)
        WHERE s.case_id = h.case_id AND s.state = 'held' AND s.expires_at > now()) AS held
FROM human_tasks h JOIN cases k ON k.id = h.case_id {CUSTOMER} WHERE %(case_id)s::text IS NULL OR h.case_id = %(case_id)s
ORDER BY h.status DESC, h.urgent DESC, h.blocking DESC, h.id
"""
LATEST = f"""
SELECT * FROM (
  SELECT k.finished_at AS at, c.name || ': ' || k.reason AS text, k.id AS case_id FROM cases k {CUSTOMER} WHERE k.status = 'finished'
  UNION ALL
  SELECT h.created_at, c.name || ': ' || h.reason, h.case_id FROM human_tasks h JOIN cases k ON k.id = h.case_id {CUSTOMER}
  UNION ALL
  SELECT k.created_at, (o.window_start + 11) % 12 + 1 || ' to ' || (o.window_start + 13) % 12 + 1 || ' offered to ' || c.name, k.id FROM offers o JOIN cases k ON k.id = o.case_id {CUSTOMER}
) x WHERE at IS NOT NULL ORDER BY at DESC LIMIT 12
"""
SLOT_NOW = """(SELECT jsonb_build_object('day', d.label, 'window', s.window_start, 'technician', t.name) FROM schedule s
  JOIN day_status d USING (day) JOIN technicians t ON t.id = s.technician_id WHERE s.visit_id = coalesce(v.id, w.id) AND s.state = 'booked')"""
SLOT_BEFORE = """(SELECT jsonb_build_object('day', 'tomorrow', 'window', v.first_window, 'technician', t.name)
  FROM technicians t WHERE t.id = v.first_technician)"""
CALL = f"""
SELECT k.id AS case_id, coalesce(v.id, w.id) AS visit_id, CASE WHEN w.id IS NULL THEN 'reminder' ELSE 'offer' END AS purpose,
       c.name AS customer, c.area, c.lang, coalesce(v.appliance, w.appliance) AS appliance, coalesce(k.status, 'ready') AS status,
       coalesce(k.attempt, 1) AS attempt, k.result, k.reason, coalesce(k.channel, 'call') AS channel, coalesce(k.with_person, false) AS with_person,
       {SLOT_BEFORE} AS slot_before, {SLOT_NOW} AS slot_now,
       EXISTS (SELECT 1 FROM do_not_call n WHERE n.phone = c.phone) AS do_not_call,
       ARRAY(SELECT DISTINCT h.kind FROM human_tasks h WHERE h.case_id = k.id ORDER BY h.kind) AS flags,
       EXISTS (SELECT 1 FROM human_tasks h WHERE h.case_id = k.id AND h.urgent AND h.status = 'open') AS urgent,
       (SELECT min(a.started_at) FROM call_attempts a WHERE a.case_id = k.id) AS started_at,
       (SELECT extract(epoch FROM coalesce(a.ended_at, now()) - a.started_at)::int FROM call_attempts a
        WHERE a.case_id = k.id AND a.outcome IN ('ringing', 'answered') ORDER BY a.attempt DESC LIMIT 1) AS seconds,
       EXISTS (SELECT 1 FROM call_responses r WHERE r.case_id = k.id AND r.type IN ('start', 'key', 'speech') AND r.channel = 'call') AS answered,
       coalesce(v.landmark, (SELECT r.value FROM call_responses r WHERE r.case_id = k.id AND r.type = 'location'
                             ORDER BY r.at DESC LIMIT 1)) AS landmark,
       coalesce(p.corrected ->> 'why', p.why) AS why, coalesce(p.corrected ->> 'mood', p.mood) AS mood,
       p.unsure, p.repeated, p.wants_person, ARRAY(SELECT jsonb_object_keys(p.corrected)) AS corrected
"""
OPEN = """
SELECT tw.technician_id, tw.day, tw.window_start, coalesce(
  (SELECT c.name || CASE o.result WHEN 'asking' THEN ' is being asked about this time' ELSE ' was asked, and a person is deciding' END
   FROM offers o JOIN waiting_list w ON w.id = o.waiting_id JOIN customers c ON c.id = w.customer_id
   WHERE (o.day, o.window_start) = (tw.day, tw.window_start) AND o.result IN ('asking', 'with_human') ORDER BY o.result LIMIT 1),
  tw.open_reason, 'Free: no customer has this time') AS open_reason
FROM technician_windows tw
"""
READERS = """
SELECT read_by, count(*) AS turns, percentile_cont(0.5) WITHIN GROUP (ORDER BY read_ms)::int AS ms
FROM call_responses WHERE read_by IS NOT NULL GROUP BY read_by
"""
RULES = [
    ("Models read, code decides", "A model turns words into fixed fields. Plain code turns those fields into an action."),
    ("Their own words", "Every fact needs a quote from the customer. Code checks that they really said it."),
    ("Two readings before giving up a slot", "The whole call is read a second time. If the readings disagree, a person decides."),
    ("Danger never waits for a model", "A word list finds it first. A model can raise an alarm too, but only a person can clear it."),
    ("A maybe is not a yes", "If the customer sounds unsure, Pakka asks once more before it changes anything."),
    ("No answer is not a cancel", "The slot stays. We write in WhatsApp, call once more, and then a person takes over."),
    ("Do not call me", "Stops calls and messages at once. The visit is not cancelled."),
    ("One slot, one customer", "A database key makes a double booking impossible, even when two people say yes together."),
    ("Fair waiting list", "A free slot goes to the person it is hardest to find a time for, then to the one who waited longest."),
]


async def board_view(conn, voice: bool) -> dict:
    async def rows(sql: str) -> list[dict]:
        return await (await conn.execute(sql)).fetchall()

    days = await rows("SELECT * FROM day_status ORDER BY day")
    technicians = await rows(
        "SELECT t.id, t.name, array_agg(k.appliance ORDER BY k.appliance) AS skills FROM technicians t"
        " JOIN technician_skills k ON k.technician_id = t.id GROUP BY t.id ORDER BY t.name DESC"
    )
    works = {(r["technician_id"], r["day"], r["window_start"]): r["open_reason"] for r in await rows(OPEN)}
    taken = {
        (r["technician_id"], r["day"], r["window_start"]): r
        for r in await rows(
            "SELECT s.*, v.status AS visit_status, coalesce(cv.name, co.name) AS customer FROM schedule s"
            " LEFT JOIN visits v ON v.id = s.visit_id LEFT JOIN customers cv ON cv.id = v.customer_id"
            " LEFT JOIN cases k ON k.id = s.case_id LEFT JOIN visits kv ON kv.id = k.visit_id LEFT JOIN waiting_list kw ON kw.id = k.waiting_id"
            " LEFT JOIN customers co ON co.id = coalesce(kv.customer_id, kw.customer_id)"
            " WHERE NOT (s.state = 'held' AND s.expires_at < now())"
        )
    }

    def cell(tech: str, day, window: int) -> dict:
        row = taken.get((tech, day, window))
        state = row["state"] if row else "open" if (tech, day, window) in works else "off"
        keys = ("visit_id", "customer", "appliance", "visit_status", "case_id", "reason", "quote")
        found = {k: row[k] if row else None for k in keys}
        if row and row["visit_id"]:
            found["case_id"] = calls.get(row["visit_id"])
        if state == "open":
            found["reason"] = works[tech, day, window]
        return {"window": window, "state": state, **found}

    calls = {r["who"]: r["id"] for r in await rows("SELECT coalesce(visit_id, waiting_id) AS who, id FROM cases ORDER BY created_at")}

    waiting = await rows(
        "SELECT w.id, c.name AS customer, c.lang, w.appliance, w.windows, w.waiting_since, w.status"
        " FROM waiting_list w JOIN customers c ON c.id = w.customer_id"
    )
    tasks = await (await conn.execute(TASKS, {"case_id": None})).fetchall()
    summary = await (
        await conn.execute(
            """
            SELECT count(*) AS total, count(*) FILTER (WHERE v.status IN ('confirmed', 'moved', 'cancelled')) AS settled,
                   count(*) FILTER (WHERE coalesce(k.status, 'ready') = 'ready') AS not_called,
                   (SELECT count(*) FROM waiting_list WHERE status = 'filled') AS refilled
            FROM visits v JOIN day_status d ON d.label = 'tomorrow' AND d.day = v.booked_for LEFT JOIN cases k ON k.visit_id = v.id
            WHERE v.source = 'booking'
            """
        )
    ).fetchone()
    return {
        "summary": summary | {"needs_you": sum(t["status"] == "open" for t in tasks)},
        "latest": await rows(LATEST),
        "day": days[0]["day"],
        "closed": days[0]["closed_at"] is not None,
        "report": days[0]["report"],
        "days": [{"day": d["day"], "label": d["label"]} for d in days],
        "windows": WINDOWS,
        "voice": voice,
        "technicians": [{**t, "cells": {d["label"]: [cell(t["id"], d["day"], w) for w in WINDOWS] for d in days}} for t in technicians],
        "visits": await rows(
            """
            SELECT v.id, c.name AS customer, c.lang, c.area, v.appliance, v.status, v.problem, v.landmark,
                   CASE WHEN s.visit_id IS NOT NULL THEN
                     jsonb_build_object('day', sd.label, 'window', s.window_start, 'technician', t.name) END AS slot,
                   k.id AS case_id, k.status AS case_status, k.result,
                   EXISTS (SELECT 1 FROM do_not_call n WHERE n.phone = c.phone) AS do_not_call
            FROM visits v JOIN customers c ON c.id = v.customer_id
            JOIN day_status d ON d.label = 'tomorrow' AND d.day = v.booked_for
            LEFT JOIN schedule s ON s.visit_id = v.id AND s.state = 'booked' LEFT JOIN day_status sd ON sd.day = s.day
            LEFT JOIN technicians t ON t.id = s.technician_id LEFT JOIN cases k ON k.visit_id = v.id
            WHERE v.source = 'booking' ORDER BY length(v.id), v.id
            """
        ),
        "waiting": [
            {**w, "since": w["waiting_since"].astimezone(IST).date(), "options": len(w["windows"])} for w in order_waiting(waiting)
        ],
        "offers": await rows(
            """
            SELECT o.case_id, o.waiting_id, c.name AS customer, o.result, o.why, k.status AS case_status,
                   jsonb_build_object('day', d.label, 'window', o.window_start) AS slot
            FROM offers o JOIN waiting_list w ON w.id = o.waiting_id JOIN customers c ON c.id = w.customer_id
            JOIN day_status d ON d.day = o.day JOIN cases k ON k.id = o.case_id ORDER BY k.created_at DESC
            """
        ),
        "tasks": tasks,
    }


async def readers(conn) -> dict:
    """How many sentences each reader understood, and its median time."""
    found = {r["read_by"]: {"turns": r["turns"], "ms": r["ms"]} for r in await (await conn.execute(READERS)).fetchall()}
    return {by: found.get(by, {"turns": 0, "ms": None}) for by in ("jev", "haiku", "rule")}


async def calls_view(conn) -> dict:
    """Every visit of tomorrow, called or not, and then the offers."""
    calls = await (
        await conn.execute(
            f"""
            {CALL} FROM visits v JOIN customers c ON c.id = v.customer_id JOIN day_status day ON day.label = 'tomorrow' AND day.day = v.booked_for
            LEFT JOIN cases k ON k.visit_id = v.id LEFT JOIN waiting_list w ON false LEFT JOIN dispositions p ON p.case_id = k.id
            WHERE v.source = 'booking' ORDER BY length(v.id), v.id
            """
        )
    ).fetchall()
    offers = await (
        await conn.execute(
            f"{CALL} FROM cases k {CUSTOMER} LEFT JOIN dispositions p ON p.case_id = k.id WHERE k.purpose = 'offer' ORDER BY k.created_at"
        )
    ).fetchall()
    return {"calls": calls + offers, "readers": await readers(conn)}


async def case_view(conn, case: dict, state: dict) -> dict:
    """One conversation: what was said on every channel, what code did, and what happened because of it."""
    case_id = case["id"]
    facts = await (
        await conn.execute(f"{CALL} FROM cases k {CUSTOMER} LEFT JOIN dispositions p ON p.case_id = k.id WHERE k.id = %s", (case_id,))
    ).fetchone()
    messages = await (await conn.execute("SELECT * FROM messages WHERE case_id = %s ORDER BY at, id", (case_id,))).fetchall()
    tasks = await (await conn.execute(TASKS, {"case_id": case_id})).fetchall()
    done = case["status"] in ("paused", "finished")
    place = {"landmark": facts["landmark"]} if facts["landmark"] else {}  # after the call it can be newer than the graph's
    labels = ("why", "mood", "unsure", "repeated", "wants_person", "corrected")
    disposition = {
        "line": "answered" if facts["answered"] else "no_answer", "visit": case["result"], "flags": facts["flags"],
        **{k: facts[k] for k in labels},
    }  # fmt: skip
    readings = state.get("readings", [])
    return {
        **{k: v for k, v in facts.items() if k not in (*labels, "answered", "landmark")},
        "ended": not case["with_person"] and (bool(state["ended"]) or case["status"] in ("paused", "finished", "retry")),
        "awaiting": state["awaiting"], "menu": [{"key": key, "label": label} for key, label in live_menu(state)],
        "choice": state["choice"],
        "details": state["details"] | place if done else place | state["details"],
        "offer": state["offer"], "statements": state["statements"],
        "turn": state["event"].get("turn", 0) if state.get("event") else 0,
        "timeline": _timeline(state, messages, case["lang"]), "readings": readings, "timings": state.get("timings") or None,
        "disposition": disposition if done else None, "tasks": tasks, "next": await _what_happened_next(conn, case),
        "phone": {
            "home": f"Pin in {case['area']}, Pune",
            "threads": {ch: [_on_phone(m) for m in messages if m["channel"] == ch] for ch in ("whatsapp", "sms")},
        },
    }  # fmt: skip


async def whole_call(conn, case_id: str, state: dict) -> list[dict]:
    """Every line of the conversation in order, also those after a person took over."""
    messages = await (await conn.execute("SELECT * FROM messages WHERE case_id = %s ORDER BY at, id", (case_id,))).fetchall()
    return [item for item in _timeline(state, messages, "") if item["kind"] == "line"]


def _timeline(state: dict, messages: list[dict], lang: str) -> list[dict]:
    """Lines and steps come from LangGraph's state. Messages that were not part of the talk come from their table."""
    lines = [{"kind": "line", "lang": lang, **t} for t in state.get("transcript", [])]
    steps = [{"kind": "step", **d} for d in state.get("decisions", [])]
    other = []
    for m in messages:
        at = m["at"].astimezone(UTC).isoformat()
        if m["channel"] == "call":  # said while a person had the call, or after it was finished
            by = {"pakka": "code", "person": "person", "customer": "speech"}[m["sender"]]
            other.append(
                {
                    "kind": "line",
                    "lang": m["lang"],
                    "who": m["sender"],
                    "text": m["text"],
                    "by": by,
                    "channel": "call",
                    "turn": None,
                    "at": at,
                }
            )
        elif not m["spoken"]:
            other.append(
                {"kind": "message", "at": at, **{k: m[k] for k in ("channel", "id", "text", "lang", "status")}, "who": m["sender"]}
            )
    return sorted(lines + steps + other, key=lambda item: item["at"])


def _on_phone(m: dict) -> dict:
    keys = ("id", "at", "text", "lang", "buttons", "wants", "status")
    return {**{k: m[k] for k in keys}, "out": m["sender"] != "customer", "answered": m["answer"]}


OFFER_WORDS = {
    "asking": "being asked", "accepted": "said yes", "declined": "did not take it", "no_answer": "did not answer",
    "with_human": "a person will decide", "day_closed": "the day closed first",
    "slot_gone": "the time was already taken", "do_not_call": "asked us not to call",
}  # fmt: skip


async def _what_happened_next(conn, case: dict) -> list[dict]:
    """The slot this call gave up, and everyone who was asked about it."""
    offers = await (
        await conn.execute(
            """
            SELECT o.*, c.name, k.created_at FROM offers o JOIN cases k ON k.id = o.case_id
            JOIN waiting_list w ON w.id = o.waiting_id JOIN customers c ON c.id = w.customer_id
            WHERE o.freed_key LIKE '%%-' || %(id)s
               OR (o.freed_key = (SELECT freed_key FROM offers WHERE case_id = %(id)s) AND k.created_at > %(made)s)
            ORDER BY k.created_at
            """,
            {"id": case["id"], "made": case["created_at"]},
        )
    ).fetchall()
    return [
        {
            "at": o["created_at"],
            "text": f"{slot_words('tomorrow', o['window_start'], 'en').split(', ')[1]} offered to {o['name']}: {OFFER_WORDS[o['result']]}",
            "case_id": o["case_id"],
        }
        for o in offers
    ]


async def data_view(conn, mongo) -> dict:
    """The exact files in db/ and queries/, with what they return right now."""
    schedule_sql = (ROOT / "queries" / "schedule.sql").read_text()
    human, sample = [], None
    try:
        human = [d async for d in mongo.calls.find({"sent_to_human": True}).sort("updated_at", -1).limit(20)]
        sample = human[0] if human else await mongo.calls.find_one(sort=[("updated_at", -1)])
        mongo_down = False
    except PyMongoError:  # calls go on without MongoDB, and so does the rest of this page
        mongo_down = True
    return {
        "rules": [{"title": title, "text": text} for title, text in RULES],
        "faq": await (await conn.execute("SELECT id, question, answer_en, needs_human FROM faq ORDER BY id")).fetchall(),
        "readers": await readers(conn),
        "schema_sql": (ROOT / "db" / "schema.sql").read_text(),
        "schedule_sql": schedule_sql,
        "schedule_rows": await (await conn.execute(schedule_sql)).fetchall(),
        "human_query": (ROOT / "queries" / "human_cases.js").read_text(),
        "human_cases": [
            {"_id": d["_id"], "customer": d["customer"], "result": d["result"], "tasks": d["tasks"], "updated_at": d["updated_at"]}
            for d in human
        ],
        "sample_document": sample,
        "mongo_down": mongo_down,
    }
