"""Postgres pool, schema loading and mock data."""

import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from pakka.settings import ROOT

TABLES = (
    "customers, technicians, technician_skills, windows, technician_windows, visits, waiting_list,"
    " cases, schedule, call_attempts, call_responses, offers, human_tasks, messages, dispositions, do_not_call, outbox, day_status"
)
IST = ZoneInfo("Asia/Kolkata")

TECHNICIANS = {
    "ravi": ("Ravi", ["ac", "fridge"], [10, 12, 14, 16]),
    "salma": ("Salma", ["washing_machine", "fridge", "microwave"], [10, 12, 14, 16]),
    "imran": ("Imran", ["ac", "washing_machine"], [12, 14, 16]),
}
# visit, customer, language, area, appliance, technician, window
VISITS = [
    ("V1", "Meena Joshi", "hinglish", "Kothrud", "ac", "ravi", 10),
    ("V2", "Arjun Nair", "en", "Baner", "washing_machine", "salma", 10),
    ("V3", "Farah Khan", "en", "Camp", "fridge", "ravi", 12),
    ("V4", "Suresh Patil", "hi", "Hadapsar", "ac", "imran", 12),
    ("V5", "Lata Deshmukh", "hinglish", "Aundh", "washing_machine", "salma", 12),
    ("V6", "George Mathew", "en", "Viman Nagar", "ac", "imran", 14),
    ("V7", "Kavita Rao", "en", "Wakad", "fridge", "ravi", 14),
    ("V8", "Imtiaz Shaikh", "hi", "Kondhwa", "microwave", "salma", 14),
    ("V9", "Pooja Sinha", "hinglish", "Pashan", "microwave", "salma", 16),
    ("V10", "Dinesh Gupta", "hi", "Nigdi", "washing_machine", "imran", 16),
]
DAY_AFTER = [
    ("D1", "Rekha Iyer", "en", "Baner", "ac", "ravi", 10),
    ("D2", "Mohan Kulkarni", "hi", "Kothrud", "washing_machine", "salma", 12),
    ("D3", "Tara Fernandes", "en", "Camp", "fridge", "ravi", 14),
    ("D4", "Vikram Shah", "hinglish", "Aundh", "ac", "imran", 16),
]
# waiting id, customer, language, area, appliance, windows that suit them; longest waiting first
WAITING = [
    ("W1", "Nisha Pawar", "hinglish", "Karve Nagar", "washing_machine", [10, 12, 14, 16]),
    ("W2", "Thomas George", "en", "Kharadi", "fridge", [10, 12]),
    ("W3", "Sunita Yadav", "hi", "Bibwewadi", "ac", [10]),
    ("W4", "Rohan Mehta", "en", "Warje", "microwave", [14, 16]),
]


def open_pool(url: str) -> AsyncConnectionPool:
    return AsyncConnectionPool(url, min_size=2, max_size=20, open=False, kwargs={"row_factory": dict_row, "autocommit": True})


async def make_tables(pool: AsyncConnectionPool) -> bool:
    """Run schema.sql on the first start, or when the file has changed. True if the tables are new and empty.

    All data here is mock data, so old tables are replaced, not migrated. LangGraph's own tables are kept."""
    schema = (ROOT / "db" / "schema.sql").read_text()
    version = hashlib.sha256(schema.encode()).hexdigest()[:12]  # kept as a comment on the schedule table
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(1)")
        made = await (await conn.execute("SELECT obj_description(to_regclass('schedule')) AS version")).fetchone()
        if made["version"] == version:
            return False
        await conn.execute(f"DROP TABLE IF EXISTS {TABLES}, faq CASCADE")
        await conn.execute(schema)
        await conn.execute(f"COMMENT ON TABLE schedule IS '{version}'")
    return True


async def reset(pool: AsyncConnectionPool) -> None:
    """Fresh mock data. LangGraph's own tables and the FAQ are kept."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(1)")
        await conn.execute(f"TRUNCATE {TABLES}")
        await _seed(conn)


async def _seed(conn) -> None:
    today = datetime.now(IST).date()
    days = {"tomorrow": today + timedelta(days=1), "day_after": today + timedelta(days=2)}
    for label, day in days.items():
        await conn.execute("INSERT INTO day_status (day, label) VALUES (%s, %s)", (day, label))
        for window in (10, 12, 14, 16):
            await conn.execute("INSERT INTO windows VALUES (%s, %s)", (day, window))
    for tech, (name, skills, windows) in TECHNICIANS.items():
        await conn.execute("INSERT INTO technicians VALUES (%s, %s)", (tech, name))
        for skill in skills:
            await conn.execute("INSERT INTO technician_skills VALUES (%s, %s)", (tech, skill))
        for day in days.values():
            for window in windows:
                await conn.execute("INSERT INTO technician_windows VALUES (%s, %s, %s)", (tech, day, window))

    async def customer(key: str, n: int, name: str, lang: str, area: str) -> str:
        phone = f"+91 00000 {n:05d}"  # not a dialable number
        await conn.execute("INSERT INTO customers VALUES (%s, %s, %s, %s, %s)", (f"C-{key}", name, phone, lang, area))
        return f"C-{key}"

    booked = [(row, days["tomorrow"]) for row in VISITS] + [(row, days["day_after"]) for row in DAY_AFTER]
    for n, ((visit, name, lang, area, appliance, tech, window), day) in enumerate(booked, 1):
        who = await customer(visit, n, name, lang, area)
        await conn.execute(
            "INSERT INTO visits (id, customer_id, appliance, booked_for, first_window, first_technician) VALUES (%s, %s, %s, %s, %s, %s)",
            (visit, who, appliance, day, window, tech),
        )
        await conn.execute(
            "INSERT INTO schedule (technician_id, day, window_start, state, appliance, visit_id, reason)"
            " VALUES (%s, %s, %s, 'booked', %s, %s, 'Booked earlier, not confirmed yet')",
            (tech, day, window, appliance, visit),
        )
    for n, (waiting, name, lang, area, appliance, windows) in enumerate(WAITING):
        who = await customer(waiting, 100 + n, name, lang, area)
        since = datetime.now(IST) - timedelta(days=6 - n)
        await conn.execute(
            "INSERT INTO waiting_list (id, customer_id, appliance, windows, waiting_since) VALUES (%s, %s, %s, %s, %s)",
            (waiting, who, appliance, windows, since),
        )
