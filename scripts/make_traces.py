"""Make one successful and one failed trace in LangSmith, each a whole call with the real models.

    uv run python scripts/make_traces.py

The failure is real: the database connection is cut while the result is being saved. The same hang-up is then sent again,
in a third trace, to show that the call goes on from its last saved step and nothing happens twice.
Uses its own database (pakka_cases), so a running demo is not touched.
"""

import asyncio
import sys
import uuid

import psycopg
from langsmith import Client, trace

from pakka.api import live_brain
from pakka.contracts import Event
from pakka.engine import Engine
from pakka.settings import get_settings

VISIT = "V1"
CALL = [("start", ""), ("key", "1"), ("speech", "Actually I will not be home. How much will the gas filling cost?"), ("key", "2")]
WAITS_TO_SAVE = "SELECT pid FROM pg_stat_activity WHERE datname = current_database() AND wait_event = 'advisory' AND query LIKE '%offers%'"


async def play(engine: Engine, case_id: str, steps: list[Event]) -> dict:
    for event in steps:
        done = await engine.send(case_id, event)
    return done["view"]


def new_events(steps: list[tuple]) -> list[Event]:
    return [Event(event_id=uuid.uuid4().hex, type=kind, value=value) for kind, value in steps]


async def traced(name: str, engine: Engine, case_id: str, steps: list[Event]) -> tuple[str, dict | None]:
    """One trace for the whole call. An error is kept in the trace and does not stop this script."""
    view = None
    run = trace(name, run_type="chain", inputs={"steps": [f"{e.type} {e.value}".strip() for e in steps]}, metadata={"case_id": case_id})
    try:
        with run as tree:
            view = await play(engine, case_id, steps)
            tree.end(outputs={"result": view["result"], "reason": view["reason"]})
    except psycopg.OperationalError as error:
        print(f"  the call broke: {type(error).__name__}: {error}")
    return str(run.new_run.id), view


async def cut_the_connection(url: str) -> None:
    """Hold the lock that saving needs, wait until the call is at that point, and end its database connection."""
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute("SELECT pg_advisory_lock(hashtext('offers'))")
        for _ in range(600):
            found = await (await conn.execute(WAITS_TO_SAVE)).fetchone()
            if found:
                await conn.execute("SELECT pg_terminate_backend(%s)", (found[0],))
                return
            await asyncio.sleep(0.1)


async def main() -> None:
    settings = get_settings()
    if not settings.langsmith_api_key:
        sys.exit("Add LANGSMITH_API_KEY to .env first.")
    url = settings.database_url.rsplit("/", 1)[0] + "/pakka_cases"
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'pakka_cases'").fetchone():
            conn.execute("CREATE DATABASE pakka_cases")
    engine = Engine(settings.model_copy(update={"database_url": url, "mongo_db": "pakka_cases"}), live_brain)
    await engine.open()

    await engine.reset()
    case_id = await engine.new_call(VISIT)
    good, view = await traced("Successful call", engine, case_id, new_events([*CALL, ("hangup", "")]))
    print(f"successful: {good}  {view['result']}: {view['reason']}")

    await engine.reset()
    case_id = await engine.new_call(VISIT)
    hang_up = new_events([("hangup", "")])
    cutting = asyncio.create_task(cut_the_connection(url))
    bad, view = await traced("Failed call: database connection lost while saving", engine, case_id, new_events(CALL) + hang_up)
    await cutting
    assert view is None, "the connection was not cut in time"
    print(f"failed:     {bad}")

    again, view = await traced("The same call goes on after the failure", engine, case_id, hang_up)
    async with engine.pool.connection() as conn:
        offers = (await (await conn.execute("SELECT count(*) AS n FROM offers")).fetchone())["n"]
    print(f"continued:  {again}  {view['result']}: {view['reason']}; the slot was offered {offers} time(s)")
    await engine.close()
    Client().flush()


asyncio.run(main())
