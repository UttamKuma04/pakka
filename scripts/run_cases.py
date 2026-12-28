"""Run the eight cases once with the real models, each on a fresh board, and write results/cases.md.

    uv run python scripts/run_cases.py            all eight, English
    uv run python scripts/run_cases.py 4 6        only these

Uses its own databases (pakka_cases), so a running demo is not touched.
"""

import asyncio
import json
import sys
import uuid

import psycopg

from pakka.api import live_brain
from pakka.contracts import Event
from pakka.engine import Engine
from pakka.settings import ROOT, get_settings

# number, title, visit, steps, what must be true at the end: (visit status, slot, sent to a person)
CASES = [
    (1, "Presses 7", "V2", [("start", ""), ("key", "7"), ("key", "1"), ("hangup", "")], ("confirmed", ("tomorrow", 10), False)),
    (2, "Does not answer", "V2", [("no_answer", "no answer"), ("no_answer", "no answer")], ("unconfirmed", ("tomorrow", 10), True)),
    (3, "Presses 1, then: Actually, I will not be home", "V1",
     [("start", ""), ("key", "1"), ("speech", "Actually, I will not be home"), ("key", "2"), ("hangup", "")], ("cancelled", None, False)),
    (4, "Come sometime after lunch, maybe", "V1",
     [("start", ""), ("speech", "Come sometime after lunch, maybe"), ("key", "1"),
      ("speech", "The AC is not cooling at all"), ("speech", "Next to the State Bank ATM")], ("moved", ("tomorrow", 16), False)),
    (5, "Asks for a full slot", "V3",
     [("start", ""), ("key", "3"), ("speech", "2 to 4 please"), ("speech", "yes, that is fine, I will take it"), ("hangup", "")],
     ("moved", ("tomorrow", 16), False)),
    (6, "Reports a burning smell", "V8", [("start", ""), ("speech", "मशीन से जलने की बदबू आ रही है")], ("unconfirmed", ("tomorrow", 14), True)),
    (7, "How much will the repair cost?", "V2",
     [("start", ""), ("speech", "How much will the repair cost?"), ("key", "1"), ("hangup", "")], ("confirmed", ("tomorrow", 10), False)),
    (8, "Do not call me again", "V5", [("start", ""), ("speech", "Do not call me again")], ("unconfirmed", ("tomorrow", 12), True)),
]  # fmt: skip


async def run_case(engine: Engine, number: int, title: str, visit: str, steps: list, want: tuple) -> dict:
    await engine.reset()
    case_id, before = await engine.new_call(visit), await slot(engine, visit)
    for kind, value in steps:
        await engine.send(case_id, Event(event_id=uuid.uuid4().hex, type=kind, value=value))
    async with engine.pool.connection() as conn:
        status = (await (await conn.execute("SELECT status FROM visits WHERE id = %s", (visit,))).fetchone())["status"]
        tasks = await (await conn.execute("SELECT kind, reason, urgent, blocking, do_not_phone FROM human_tasks ORDER BY id")).fetchall()
        saved = await (await conn.execute("SELECT type, value FROM call_responses ORDER BY at")).fetchall()
        offers = await (await conn.execute("SELECT why FROM offers")).fetchall()
    view, after = await engine.view(case_id), await slot(engine, visit)
    got = (status, after, any(t["blocking"] for t in tasks))
    return {
        "number": number, "title": title, "visit": visit, "passed": got == want, "want": want, "got": got, "before": before,
        "after": after, "view": view, "tasks": tasks, "saved": saved, "offers": offers,
    }  # fmt: skip


async def slot(engine: Engine, visit: str) -> tuple | None:
    async with engine.pool.connection() as conn:
        row = await (
            await conn.execute("SELECT label, window_start FROM schedule JOIN day_status USING (day) WHERE visit_id = %s", (visit,))
        ).fetchone()
    return (row["label"], row["window_start"]) if row else None


def show(s: tuple | None) -> str:
    return f"{s[0].replace('_', ' ')} {s[1]}:00-{s[1] + 2}:00" if s else "no slot (given up)"


def page(results: list[dict]) -> str:
    passed = sum(r["passed"] for r in results)
    out = ["# The eight test cases", "", f"{passed} of {len(results)} passed. Each case ran once with the real models on a fresh board.",
           "Pass or fail is decided by code from the final database state. Run again: `uv run python scripts/run_cases.py`.", "",
           "| # | Case | Result | Slot before | Slot after | For a person |", "|---|---|---|---|---|---|"]  # fmt: skip
    for r in results:
        tasks = "; ".join(
            t["reason"] + (" (urgent)" if t["urgent"] else "") + (" (do not phone)" if t["do_not_phone"] else "") for t in r["tasks"]
        )
        out.append(f"| {r['number']} | {r['title']} | {'pass' if r['passed'] else 'FAIL'}: {r['got'][0]} | {show(r['before'])}"
                   f" | {show(r['after'])} | {tasks or 'nothing'} |")  # fmt: skip
    for r in results:
        out += ["", f"## Case {r['number']}: {r['title']}", ""]
        out += [f"- **{'Customer' if t['who'] == 'customer' else 'Pakka'}**{' (Sarvam)' if t.get('by') == 'sarvam' else ''}: {t['text']}"
                for t in r["view"]["timeline"] if t["kind"] == "line"]  # fmt: skip
        out += ["", "Saved responses: " + (", ".join(f"`{s['type']}{' ' + s['value'] if s['value'] else ''}`" for s in r["saved"]))]
        out += [f"Decision: {r['view']['reason']}"]
        out += [f"Freed slot: {o['why']}" for o in r["offers"]]
    return "\n".join(out) + "\n"


async def main() -> None:
    settings = get_settings()
    base, _ = settings.database_url.rsplit("/", 1)
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'pakka_cases'").fetchone():
            conn.execute("CREATE DATABASE pakka_cases")
    engine = Engine(settings.model_copy(update={"database_url": f"{base}/pakka_cases", "mongo_db": "pakka_cases"}), live_brain)
    await engine.open()
    only = {int(a) for a in sys.argv[1:]}
    results = []
    for case in CASES:
        if only and case[0] not in only:
            continue
        result = await run_case(engine, *case)
        results.append(result)
        print(
            f"case {result['number']}: {'pass' if result['passed'] else 'FAIL'}  got {result['got']}  {[(x['by'], x['ms'], x['sure']) for x in result['view']['readings']]}"
        )
        if case[0] == 4:
            document = await engine.mongo.calls.find_one({"_id": result["view"]["case_id"]})
            (ROOT / "results" / "sample_call.json").write_text(json.dumps(document, ensure_ascii=False, indent=2, default=str) + "\n")
    if not only:
        (ROOT / "results" / "cases.md").write_text(page(results))
    await engine.close()


asyncio.run(main())
