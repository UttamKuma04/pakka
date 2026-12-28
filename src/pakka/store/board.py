"""The board: which technician slots are free, held, accepted or booked. Only code changes it.

Taking a slot is immediate (held, then accepted). Giving one up happens only in `commit_*`, after the call.
"""

from contextlib import suppress
from dataclasses import dataclass
from datetime import date
from itertools import permutations

from psycopg import AsyncConnection


class SlotGone(Exception):
    """The slot cannot be given any more; nothing was changed."""


@dataclass(frozen=True)
class Slot:
    day: str  # "tomorrow" or "day_after"
    window: int
    technician: str

    def as_dict(self) -> dict:
        return {"day": self.day, "window": self.window, "technician": self.technician}


async def day_of(conn: AsyncConnection, label: str) -> date:
    row = await (await conn.execute("SELECT day FROM day_status WHERE label = %s", (label,))).fetchone()
    return row["day"]


async def is_closed(conn: AsyncConnection) -> bool:
    row = await (await conn.execute("SELECT closed_at FROM day_status WHERE label = 'tomorrow'")).fetchone()
    return row["closed_at"] is not None


async def free_slots(conn: AsyncConnection, appliance: str) -> list[Slot]:
    """Free slots with a technician who repairs this appliance, earliest first. An expired hold is free."""
    rows = await conn.execute(
        """
        SELECT d.label, tw.window_start, tw.technician_id
        FROM technician_windows tw
        JOIN day_status d USING (day)
        JOIN technician_skills k ON k.technician_id = tw.technician_id AND k.appliance = %s
        LEFT JOIN schedule s ON (s.technician_id, s.day, s.window_start) = (tw.technician_id, tw.day, tw.window_start)
             AND NOT (s.state = 'held' AND s.expires_at < now())
        WHERE s.technician_id IS NULL
        ORDER BY tw.day, tw.window_start, tw.technician_id
        """,
        (appliance,),
    )
    return [Slot(r["label"], r["window_start"], r["technician_id"]) for r in await rows.fetchall()]


async def hold(conn: AsyncConnection, case_id: str, slot: Slot, appliance: str, seconds: int) -> bool:
    """Hold a slot for one live call. False if somebody else was faster (the primary key decides), or if taking it
    would leave a job already promised in this window without a technician who can do it."""
    async with conn.transaction():
        day = await day_of(conn, slot.day)
        await lock_case(conn, case_id, (day, slot.window))
        await release_holds(conn, case_id)
        try:
            async with conn.transaction():
                won = await conn.execute(
                    """
                    INSERT INTO schedule (technician_id, day, window_start, state, appliance, case_id, expires_at, reason)
                    VALUES (%s, %s, %s, 'held', %s, %s, now() + make_interval(secs => %s), 'Being offered on a call')
                    ON CONFLICT (technician_id, day, window_start) DO UPDATE
                      SET appliance = excluded.appliance, case_id = excluded.case_id, expires_at = excluded.expires_at
                      WHERE schedule.state = 'held' AND schedule.expires_at < now()
                    RETURNING 1
                    """,
                    (slot.technician, day, slot.window, appliance, case_id, seconds),
                )
                if await won.fetchone() is None:
                    raise SlotGone
                rows = await _window_rows(conn, day, slot.window)
                jobs, now = [r["appliance"] for r in rows], [r["technician_id"] for r in rows]
                if fit(jobs, await _technicians(conn, day, slot.window), now) is None:
                    raise SlotGone
        except SlotGone:
            return False
    return True


async def renew_holds(conn: AsyncConnection, case_id: str, seconds: int) -> None:
    async with conn.transaction():
        await lock_case(conn, case_id)
        await conn.execute(
            "UPDATE schedule SET expires_at = now() + make_interval(secs => %s) WHERE case_id = %s AND state = 'held'",
            (seconds, case_id),
        )


async def release_holds(conn: AsyncConnection, case_id: str) -> None:
    await conn.execute("DELETE FROM schedule WHERE case_id = %s AND state = 'held'", (case_id,))


async def accept(conn: AsyncConnection, case_id: str, day: str, window: int) -> Slot:
    """The customer said yes: the hold stops expiring. An earlier accepted slot of this case is let go. Safe to repeat.

    Only the time counts. The technician may have changed since the offer, when others in this window swapped jobs."""
    async with conn.transaction():
        await lock_case(conn, case_id, (await day_of(conn, day), window))
        before = await accepted_row(conn, case_id)
        if before and (before["label"], before["window_start"]) == (day, window):
            await release_holds(conn, case_id)
            return Slot(day, window, before["technician_id"])
        await conn.execute("DELETE FROM schedule WHERE case_id = %s AND state = 'accepted'", (case_id,))
        done = await conn.execute(
            "UPDATE schedule SET state = 'accepted', expires_at = NULL, reason = 'Customer said yes, call not finished'"
            " WHERE case_id = %s AND state = 'held' AND expires_at > now() AND day = %s AND window_start = %s RETURNING technician_id",
            (case_id, await day_of(conn, day), window),
        )
        if (row := await done.fetchone()) is None:
            raise SlotGone  # rolls back, so the earlier accepted slot is kept
    return Slot(day, window, row["technician_id"])


async def take(conn: AsyncConnection, case_id: str, day: str, window: int, appliance: str, *, swap: bool) -> Slot | None:
    """This time for this customer, or None. What they already hold comes first. If that ran out and the time is still free,
    it is theirs all the same. `swap`: technicians may change jobs to make room, so any of them may be the free one."""
    with suppress(SlotGone):
        return await accept(conn, case_id, day, window)
    for slot in await working(conn, day, window) if swap else await free_slots(conn, appliance):
        if (slot.day, slot.window) == (day, window) and await hold(conn, case_id, slot, appliance, 60):
            return await accept(conn, case_id, day, window)
    return None


async def drop_unbooked(conn: AsyncConnection, case_id: str) -> None:
    """Let go of whatever this case holds or accepted but never booked."""
    await conn.execute("DELETE FROM schedule WHERE case_id = %s AND state <> 'booked'", (case_id,))


async def lock_windows(conn: AsyncConnection, *pairs: tuple[date, int]) -> None:
    for day, window in sorted(set(pairs)):
        await conn.execute("SELECT 1 FROM windows WHERE day = %s AND window_start = %s FOR UPDATE", (day, window))


async def lock_case(conn: AsyncConnection, case_id: str, *more: tuple[date, int]) -> None:
    """Lock every window this case has a row in, and `more`, before any row changes. All at once and always in the same order,
    so two calls can neither wait for each other nor overwrite each other's rows."""
    rows = await conn.execute(
        "SELECT s.day, s.window_start FROM schedule s LEFT JOIN cases k ON k.id = %s"
        " WHERE s.case_id = %s OR s.visit_id = coalesce(k.visit_id, k.waiting_id)",
        (case_id, case_id),
    )
    await lock_windows(conn, *more, *[(r["day"], r["window_start"]) for r in await rows.fetchall()])


async def still_offered(conn: AsyncConnection, case_id: str, window: int, appliance: str, seconds: int) -> bool:
    """Before a freed slot is read out: is it still kept for this customer, or free to keep again?"""
    held = await conn.execute("SELECT 1 FROM schedule WHERE case_id = %s AND state IN ('held', 'accepted')", (case_id,))
    if await held.fetchone():
        return True
    for slot in await working(conn, "tomorrow", window):
        if await hold(conn, case_id, slot, appliance, seconds):
            return True
    return False


async def booked_row(conn: AsyncConnection, visit_id: str) -> dict | None:
    return await (
        await conn.execute(
            "SELECT s.*, d.label FROM schedule s JOIN day_status d USING (day) WHERE visit_id = %s AND state = 'booked'",
            (visit_id,),
        )
    ).fetchone()


async def move(conn: AsyncConnection, case_id: str, visit_id: str, reason: str, quote: str | None) -> tuple[dict, dict]:
    """Accepted becomes booked and the old booking goes, in the caller's transaction. Returns (old, new)."""
    old = await booked_row(conn, visit_id)
    new = await accepted_row(conn, case_id)
    if old is None or new is None:
        raise SlotGone
    await lock_windows(conn, (old["day"], old["window_start"]), (new["day"], new["window_start"]))
    await conn.execute("DELETE FROM schedule WHERE visit_id = %s AND state = 'booked'", (visit_id,))
    await conn.execute(
        "UPDATE schedule SET state = 'booked', visit_id = %s, reason = %s, quote = %s WHERE case_id = %s AND state = 'accepted'",
        (visit_id, reason, quote, case_id),
    )
    return old, new


async def fill(conn: AsyncConnection, case_id: str, visit_id: str, reason: str, quote: str | None) -> dict:
    """Book a waiting customer into their accepted window, rearranging technicians inside it if needed."""
    new = await accepted_row(conn, case_id)
    if new is None:
        raise SlotGone
    await lock_windows(conn, (new["day"], new["window_start"]))
    rows = await _window_rows(conn, new["day"], new["window_start"])
    mine = next(i for i, r in enumerate(rows) if r["case_id"] == case_id and r["state"] == "accepted")
    rows[mine] |= {"state": "booked", "visit_id": visit_id, "reason": reason, "quote": quote}
    placed = fit(
        [r["appliance"] for r in rows], await _technicians(conn, new["day"], new["window_start"]), [r["technician_id"] for r in rows]
    )
    if placed is None:
        raise SlotGone
    # A plain swap would break the primary key halfway, so the window is cleared and written again.
    await conn.execute("DELETE FROM schedule WHERE day = %s AND window_start = %s", (new["day"], new["window_start"]))
    for row, technician in zip(rows, placed, strict=True):
        if row["technician_id"] != technician and row["state"] == "booked" and row["visit_id"] != visit_id:
            row["reason"] += " (same time, different technician, to fit a waiting customer)"
        await conn.execute(
            "INSERT INTO schedule (technician_id, day, window_start, state, appliance, visit_id, case_id, expires_at, reason, quote)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                technician,
                row["day"],
                row["window_start"],
                row["state"],
                row["appliance"],
                row["visit_id"],
                row["case_id"],
                row["expires_at"],
                row["reason"],
                row["quote"],
            ),
        )
    return new


async def free_booking(conn: AsyncConnection, visit_id: str) -> dict | None:
    """Give up a booking, in the caller's transaction. Returns the freed row."""
    old = await booked_row(conn, visit_id)
    if old:
        await lock_windows(conn, (old["day"], old["window_start"]))
        await conn.execute("DELETE FROM schedule WHERE visit_id = %s AND state = 'booked'", (visit_id,))
    return old


# --- waiting list ---------------------------------------------------------------------------------------


def fit(appliances: list[str], technicians: dict[str, set[str]], now: list[str | None]) -> list[str] | None:
    """Give every job in one window a technician who can do it, moving as few jobs as possible. None = impossible.

    With three technicians there are at most six arrangements, so trying them all is enough.
    """
    best: tuple[int, list[str]] | None = None
    for order in permutations(technicians, len(appliances)):
        if all(job in technicians[tech] for job, tech in zip(appliances, order, strict=True)):
            moved = sum(1 for tech, was in zip(order, now, strict=True) if was and was != tech)
            if best is None or moved < best[0]:
                best = (moved, list(order))
    return best[1] if best else None


def order_waiting(waiting: list[dict]) -> list[dict]:
    """Fewest other options first, then longest waiting."""
    return sorted(waiting, key=lambda w: (len(w["windows"]), w["waiting_since"]))


async def next_waiting(
    conn: AsyncConnection, day: date, window: int, *, busy: bool = False, calls_over: bool = False
) -> tuple[dict, str, str] | None:
    """Who should be offered a freed slot: (waiting row, technician to hold, why in one line).
    `busy` looks only among those who are being asked about another slot right now.
    `calls_over` looks as if every slot that a call is holding were free again.
    Nobody is asked about the same time twice, even when two technicians become free in it. Somebody who was told
    "just taken" was never asked, so they come first again if that time becomes free after all."""
    rows = [r for r in await _window_rows(conn, day, window) if r["state"] == "booked" or not calls_over]
    technicians = await _technicians(conn, day, window)
    empty = [t for t in technicians if t not in {r["technician_id"] for r in rows}]
    if not empty:
        return None
    found = await conn.execute(
        """
        SELECT w.*, c.name, c.phone FROM waiting_list w JOIN customers c ON c.id = w.customer_id
        WHERE w.status = 'waiting' AND %s = ANY (w.windows)
          AND NOT EXISTS (SELECT 1 FROM offers o WHERE o.waiting_id = w.id AND (o.day, o.window_start) = (%s, %s)
                          AND o.result <> 'slot_gone')
          AND %s = EXISTS (SELECT 1 FROM offers o WHERE o.waiting_id = w.id AND o.result IN ('asking', 'with_human'))
          AND NOT EXISTS (SELECT 1 FROM do_not_call n WHERE n.phone = c.phone)
        """,
        (window, day, window, busy),
    )
    able = []
    for row in order_waiting(await found.fetchall()):
        jobs = [r["appliance"] for r in rows] + [row["appliance"]]
        placed = fit(jobs, technicians, [r["technician_id"] for r in rows] + [None])
        if placed:
            able.append((row, placed))
    if not able:
        return None
    row, placed = able[0]
    options = len(row["windows"])
    why = f"{row['name']} can only do {options} time{'s' if options > 1 else ''}, the fewest of the {len(able)} who fit"
    if len(able) == 1:
        why = f"{row['name']} is the only waiting customer this slot fits"
    elif len(able[1][0]["windows"]) == options:
        why += ", and has waited longest"
    if any(r["technician_id"] != t for r, t in zip(rows, placed, strict=False)):
        why += "; technicians swap jobs inside the same time"
    # After a swap their technician is still busy with another job, so until the yes any free one marks the time as taken.
    return row, placed[-1] if placed[-1] in empty else empty[0], why


async def accepted_row(conn: AsyncConnection, case_id: str) -> dict | None:
    return await (
        await conn.execute(
            "SELECT s.*, d.label FROM schedule s JOIN day_status d USING (day) WHERE case_id = %s AND state = 'accepted'", (case_id,)
        )
    ).fetchone()


async def _window_rows(conn: AsyncConnection, day: date, window: int) -> list[dict]:
    rows = await conn.execute(
        "SELECT * FROM schedule WHERE day = %s AND window_start = %s AND NOT (state = 'held' AND expires_at < now())"
        " ORDER BY technician_id",
        (day, window),
    )
    return await rows.fetchall()


async def working(conn: AsyncConnection, day: str, window: int) -> list[Slot]:
    """Every technician at work in this window, free or not. `hold` says which can really be taken."""
    return [Slot(day, window, t) for t in await _technicians(conn, await day_of(conn, day), window)]


async def _technicians(conn: AsyncConnection, day: date, window: int) -> dict[str, set[str]]:
    rows = await conn.execute(
        "SELECT technician_id, array_agg(appliance) AS skills FROM technician_windows JOIN technician_skills USING (technician_id)"
        " WHERE day = %s AND window_start = %s GROUP BY technician_id ORDER BY technician_id",
        (day, window),
    )
    return {r["technician_id"]: set(r["skills"]) for r in await rows.fetchall()}
