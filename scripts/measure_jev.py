"""Check Jev on labelled sentences, through the same code a call uses. Costs less than one US cent.

    uv run python scripts/measure_jev.py

The confidence bars in ai/jev.py were chosen on the "tuned" sentences, so only "new" is a fair test.
"""

import asyncio
import json
import statistics
import time

from pakka.ai.jev import Jev
from pakka.contracts import Heard, TurnContext
from pakka.settings import ROOT, get_settings

ASKED = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."


async def main() -> None:
    s = get_settings()
    jev = Jev(s.typesafe_api_key, s.typesafe_url, s.jev_model, 5)
    data = json.loads((ROOT / "data" / "labelled.json").read_text())
    faq = {e["id"]: f"{e['question']} {e['answer_en']}" for e in json.loads((ROOT / "data" / "faq.json").read_text())}
    gate, times = asyncio.Semaphore(8), []

    async def timed(work):
        async with gate:
            began = time.perf_counter()
            answer = await work()
            times.append((time.perf_counter() - began) * 1000)
        return answer

    async def turn(row: dict) -> str:
        """right, wrong, or passed on to Haiku (never counted as right)."""
        ctx = TurnContext(lang=row.get("lang", "hinglish"), awaiting="menu", question_asked=ASKED, customer_name="", appliance="ac",
                          current_slot="tomorrow, 10 to 12 in the morning")  # fmt: skip
        found = await timed(lambda: jev.read_turn(row["text"], ctx))
        if found is None:
            return "passed on"
        u = found[0]
        got = "danger" if u.danger else "question" if u.question else u.visit_intent
        if got == "none" and u.answer == "yes":
            got = "confirm"  # at this menu a yes confirms the visit
        if got == "confirm" and u.time and (u.time.day not in (None, "tomorrow") or 10 not in (u.time.windows or [10])):
            got = "another time"  # the call would offer a different slot
        return "right" if got == row["want"] or (row["want"] == "yes" and got == "confirm") else f"WRONG {got}"

    for name in ("tuned", "new"):
        rows = data["turns"][name]
        got = await asyncio.gather(*(turn(r) for r in rows))
        print(f"turns, {name}: {len(rows)}  right {got.count('right')}  passed on {got.count('passed on')}")
        for row, result in zip(rows, got, strict=True):
            if result.startswith("WRONG") or (row["want"] == "danger" and result != "right"):
                print(f"   {result}: {row['text']}  (is {row['want']})")

    picked = await asyncio.gather(*(timed(lambda r=r: jev.pick_faq(r["text"], faq)) for r in data["faq"]))
    print(
        f"faq: {len(picked)}  right {sum(p == r['want'] for p, r in zip(picked, data['faq'], strict=True))}  passed on {picked.count(None)}"
    )

    for call in data["calls"]:
        said = [Heard(who=who, text=text) for who, text in call["said"]]
        wish, labels = await asyncio.gather(timed(lambda s=said: jev.final_wish(s)), timed(lambda s=said: jev.review(s)))
        ok = (wish is None or wish.outcome == call["want"]) and labels and labels.why == call["why"]
        print(f"call {'ok ' if ok else 'LOOK'} wish={wish and wish.outcome} want={call['want']} labels={labels and labels.model_dump()}")

    times.sort()
    print(
        f"{len(times)} requests, median {statistics.median(times):.0f} ms, 95% under {times[int(len(times) * 0.95)]:.0f} ms, {s.jev_model}"
    )


asyncio.run(main())
