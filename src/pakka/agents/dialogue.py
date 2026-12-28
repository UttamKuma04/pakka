"""The conversation rules, in plain code. Keys and speech end up in the same few moves.

A move may take a slot at once. It never gives one up: that is left to the decision agent after the call.
"""

from copy import deepcopy
from datetime import UTC, datetime

from langgraph.config import get_stream_writer
from psycopg_pool import AsyncConnectionPool

from pakka.ai.phrases import quote_is_real, time_windows
from pakka.contracts import WINDOWS, Brain, Heard, Say, TurnContext, Understanding
from pakka.lines import BUTTONS, MENUS, appliance_words, button, line, message, slot_words
from pakka.settings import Settings
from pakka.store import board, records
from pakka.store.board import Slot

DETAILS = ("problem", "landmark")
SETTLED = ("keep", "move", "take")
SLOT_WENT = "Somebody else got this time first"


def opening_keys_work(s: dict) -> bool:
    """After "1, confirmed" the customer may still press 2 or 3, until another menu or a new slot has replaced that one."""
    offer_call = (s.get("case") or {}).get("purpose") == "offer"
    return s["awaiting"] in DETAILS and not (offer_call or s.get("other_menu") or s["choice"] in ("move", "take"))


def live_menu(s: dict) -> list[tuple[str, str]]:
    """The keys that work right now. The page, the transcript and the saved responses all use this."""
    return MENUS["menu"] if opening_keys_work(s) else MENUS[s["awaiting"]]


class Turn:
    """One step of the conversation: reads the state, says things, and returns what changed."""

    def __init__(self, state: dict, pool: AsyncConnectionPool, brain: Brain, settings: Settings) -> None:
        self.s = {k: deepcopy(v) for k, v in state.items() if k not in ("transcript", "decisions", "timings", "readings")}
        self.history = state.get("transcript", [])
        self.history_decisions = state.get("decisions", [])
        self.readings = state.get("readings", [])
        self.pool, self.brain, self.settings = pool, brain, settings
        self.said: list[dict] = []
        self.noted: list[dict] = []
        self.timings: dict = {}

    def changes(self) -> dict:
        return {**self.s, "transcript": self.said, "decisions": self.noted, "timings": self.timings}

    # --- speaking ---------------------------------------------------------------------------------------

    @property
    def case(self) -> dict:
        return self.s["case"]

    @property
    def lang(self) -> str:
        return self.case["lang"]

    @property
    def written(self) -> bool:
        """The conversation has moved to WhatsApp: same rules, but buttons instead of keys."""
        return self.case["channel"] == "whatsapp"

    @property
    def stamp(self) -> dict:
        return {"turn": self.s["event"].get("turn", 0), "at": datetime.now(UTC).isoformat()}

    def hear(self, text: str, by: str) -> None:
        self.said.append({"who": "customer", "text": text, "by": by, "channel": self.s["event"]["channel"], **self.stamp})

    def words(self, slot: dict) -> str:
        return slot_words(slot["day"], slot["window"], self.lang)

    def say(self, text: str, by: str = "code") -> None:
        get_stream_writer()({"say": Say(text=text, by=by, lang=self.lang).model_dump()})
        self.said.append({"who": "pakka", "text": text, "by": by, "channel": self.case["channel"], **self.stamp})

    def line(self, key: str, **slots: str) -> None:
        self.say(line(key, self.lang, written=self.written, **slots))

    def note(self, step: str, text: str) -> None:
        self.noted.append({"step": step, "text": text, **self.stamp})

    async def message(self, purpose: str, text: str, **extra) -> None:
        """Send something beside the call. Promised in the outbox, so it is sent once even after a crash."""
        async with self.pool.connection() as conn:
            await records.promise_message(conn, self.case["id"], purpose, text, self.lang, **extra)

    def ask(self, awaiting: str, key: str | None = None, *, speak: bool = True, **slots: str) -> None:
        """Set the open question. It is spoken at the end of the turn, after any FAQ answer."""
        self.s |= {"awaiting": awaiting, "ask": {"key": key, "slots": slots} if key else None, "speak": speak and bool(key)}
        if awaiting in ("time", "take_slot", "change_or_cancel", "after_cancel"):
            self.s["other_menu"] = True

    async def speak_question(self) -> None:
        ask, self.s["speak"] = self.s.get("ask"), False
        if not ask:
            return
        text = None
        if self.s["event"]["type"] == "speech" and self.s["awaiting"] in DETAILS and not (self.s["unclear"] or self.written):
            text = await self.brain.talk(self.s["awaiting"], self.s["event"]["value"], self.context())
        if text:
            self.say(text, "sarvam")
        else:
            self.line(ask["key"], **ask["slots"])
        if self.s["awaiting"] == "landmark" and not (self.written or self.s["location_asked"]):
            self.s["location_asked"] = True
            self.line("location_sent")
            await self.message("location", message("ask_location", self.lang), wants="location")

    def context(self) -> TurnContext:
        ask, offer = self.s.get("ask"), self.s.get("offer")
        lines = [Heard(who=t["who"], text=t["text"]) for t in (self.history + self.said)[-8:]]
        return TurnContext(
            lang=self.lang, awaiting=self.s["awaiting"], question_asked=line(ask["key"], self.lang, **ask["slots"]) if ask else "",
            customer_name=self.case["name"], appliance=self.case["appliance"], purpose=self.case["purpose"],
            current_slot=self.words(self.case["slot"]) if self.case["slot"] else "none",
            offered_slot=self.words(offer) if offer else None, history=lines,
        )  # fmt: skip

    # --- the statement ledger ---------------------------------------------------------------------------

    def state_it(self, topic: str, text: str, quote: str) -> None:
        """A newer statement on the same topic replaces the older one, and both are kept."""
        for old in self.s["statements"]:
            if old["topic"] == topic and old["status"] == "active":
                old["status"] = "replaced"
        self.s["statements"].append({"id": len(self.s["statements"]) + 1, "topic": topic, "text": text, "quote": quote, "status": "active",
                                     "turn": self.s["event"].get("turn", 0)})  # fmt: skip

    @property
    def quote(self) -> str:
        event = self.s["event"]
        if event["type"] != "key":
            return event["value"]
        return f'tapped "{self.button_label}"' if event["channel"] == "whatsapp" else f"pressed {event['value']}"

    @property
    def key_label(self) -> str:
        return next((label for key, label in live_menu(self.s) if key == self.s["event"]["value"]), "not on the menu")

    @property
    def button_label(self) -> str:
        """The words that were on the button, in the customer's language."""
        return BUTTONS.get(self.key_label, {}).get(self.lang, self.key_label)

    # --- moves ------------------------------------------------------------------------------------------

    async def open_call(self) -> None:
        self.s["opened"] = self.case["attempt"]
        name, appliance = self.case["name"].split()[0], appliance_words(self.case["appliance"], self.lang)
        if self.s["choice"]:  # they already answered in WhatsApp, so say who is calling and go on from there
            self.line("opening_again", name=name, appliance=appliance)
            return await self.speak_question()
        if self.case["purpose"] == "offer":
            async with self.pool.connection() as conn:
                window, appliance_id = self.s["offer"]["window"], self.case["appliance"]
                if not await board.still_offered(conn, self.case["id"], window, appliance_id, self.settings.hold_seconds):
                    self.line("opening_again", name=name, appliance=appliance)
                    self.line("slot_just_went")
                    return await self.decline(SLOT_WENT)
            slot = self.words(self.s["offer"])
            self.line("opening_offer", name=name, appliance=appliance, slot=slot)
            self.ask("take_offer", "menu_offer_again", speak=False, slot=slot)
        else:
            self.line("opening", name=name, appliance=appliance, slot=self.words(self.case["slot"]))
            self.ask("menu", "menu_again", speak=False)

    async def missed_call(self) -> None:
        """Nobody picked up the first time, so the same question goes to WhatsApp. An answer there goes through the same rules."""
        self.ask("menu", "menu_again", speak=False)
        slot = self.words(self.case["slot"])
        text = message("missed_call", self.lang, name=self.case["name"].split()[0], slot=slot,
                       appliance=appliance_words(self.case["appliance"], self.lang))  # fmt: skip
        await self.message("missed", text, buttons=[button(key, label, self.lang) for key, label in MENUS["menu"]])
        self.note("message", "Sent a WhatsApp message with the same question")

    def location(self) -> None:
        """They shared their location in WhatsApp, maybe in the middle of the call."""
        place = self.s["event"]["value"]
        self.s["details"]["landmark"] = place
        self.state_it("landmark", place, "shared in WhatsApp")
        self.line("got_location")
        if self.s["awaiting"] == "landmark":
            self.next_detail()
        else:
            self.s["speak"] = True

    async def confirm(self) -> None:
        if self.s["awaiting"] == "best_time":
            return self.best_time()
        first_time = self.s["choice"] != "keep"
        await self._let_go()
        self.s["choice"] = "keep"
        self.state_it("visit", "Confirmed", self.quote)
        if first_time:
            self.line("confirmed", slot=self.words(self.case["slot"]))
        self.next_detail()

    def best_time(self) -> None:
        self.s["details"]["preferred_time"] = slot_words(self.case["slot"]["day"], self.case["slot"]["window"], "en")
        self.state_it("time", "Booked time is best", self.quote)
        self.next_detail()

    async def cancel(self) -> None:
        if self.case["purpose"] == "offer":
            return await self.decline()
        await self._let_go()
        self.s["choice"] = "cancel"
        self.state_it("visit", "Cancelled", self.quote)
        self.ask("after_cancel", "cancelled")

    async def cannot_make_it(self) -> None:
        self._rule_out_current()
        self.ask("change_or_cancel", "change_or_cancel")

    @property
    def their_slot(self) -> dict:
        """The time the customer now has in mind: the new one they took, or the booked one."""
        return self.s["offer"] if self.s["choice"] in ("move", "take") and self.s["offer"] else self.case["slot"]

    def _rule_out_current(self) -> None:
        self.s["declined"] += [[slot["day"], slot["window"]] for slot in (self.case["slot"], self.their_slot)]
        self.s["choice"] = "open"
        self.state_it("visit", "Cannot make this time", self.quote)

    async def another_time(self) -> None:
        if self.s.get("offer"):
            self.s["declined"].append([self.s["offer"]["day"], self.s["offer"]["window"]])
        await self._let_go()
        self.s["choice"] = "open"
        self.state_it("visit", "Wants another time", self.quote)
        self.ask("time", "ask_time")

    async def propose(self, wish: dict, *, other: bool = False) -> None:
        """Answer a wish with one real slot: the current one, then tomorrow, then the day after, then a person.

        `other`: they asked for a change, so a day without a time does not mean their booked time."""
        current, windows, day = self.case["slot"], wish["windows"], wish["day"]
        self.s["wish"] = wish
        self.state_it("time", _wish_text(wish), wish["quote"])
        if day == "later":
            self.s["choice"] = "open"
            return self.to_human("time", "Asked for a day we cannot book yet", wish["quote"], "human_will_call")

        if len(windows) == 1:  # they now name this time themselves, so an earlier no to it is taken back
            self.s["declined"] = [[d, w] for d, w in self.s["declined"] if w != windows[0] or day not in (None, d)]
        said_no = {(d, w) for d, w in self.s["declined"]}
        fits_now = _fits(wish, current, any_time=not other)
        if fits_now and (current["day"], current["window"]) not in said_no:
            if self.s["choice"] in ("cancel", "move"):
                self.s["choice"] = "open"  # they are reconsidering, so hanging up now must not do the older thing
            self.s["offer"] = {**current, "current": True}
            return self.ask("take_slot", "current_fits", slot=self.words(current))

        self.s["choice"] = "open"
        said_no.add((current["day"], current["window"]))
        async with self.pool.connection() as conn:
            taken = await board.accepted_row(conn, self.case["id"])  # a new time they already said yes to is theirs, not full
            mine = [Slot(taken["label"], taken["window_start"], taken["technician_id"])] if taken else []
            free = [s for s in mine + await board.free_slots(conn, self.case["appliance"]) if (s.day, s.window) not in said_no]
            for slot in sorted(free, key=lambda s: _closeness(s, windows, day)):
                if slot in mine or await board.hold(conn, self.case["id"], slot, self.case["appliance"], self.settings.hold_seconds):
                    return self._offer(slot, windows, day)
        self.to_human("time", "No free slot suits them", wish["quote"], "no_slots")

    def _offer(self, slot: Slot, windows: list[int], day: str | None) -> None:
        self.s["offer"] = slot.as_dict()
        self.note("offer", f"Held {slot_words(slot.day, slot.window, 'en')}: the closest free time for this repair")
        here = self.words(self.s["offer"])
        if len(windows) == 1 and (slot.window not in windows or slot.day != (day or "tomorrow")):
            asked = slot_words(day or "tomorrow", windows[0], self.lang)
            return self.ask("take_slot", "offer_slot_full", asked=asked, slot=here)
        self.ask("take_slot", "offer_slot", slot=here)

    async def accept(self) -> None:
        offer = self.s["offer"]
        if offer.get("current"):
            return await self.keep_old()
        async with self.pool.connection() as conn:
            slot = await board.take(conn, self.case["id"], offer["day"], offer["window"], self.case["appliance"],
                                    swap=self.case["purpose"] == "offer")  # fmt: skip
        if slot is None:
            self.line("slot_just_went")
            if self.case["purpose"] == "offer":
                return await self.decline(SLOT_WENT)
            return await self.propose(self.s["wish"], other=True)
        self.s["offer"] = slot.as_dict()
        self.s["choice"] = "take" if self.case["purpose"] == "offer" else "move"
        self.state_it("visit", f"Takes {slot_words(slot.day, slot.window, 'en')}", self.quote)
        self.s["details"]["preferred_time"] = slot_words(slot.day, slot.window, "en")
        self.line("taken", slot=self.words(self.s["offer"]))
        self.next_detail()

    async def keep_old(self) -> None:
        await self._let_go()
        self.s["choice"] = "keep"
        self.state_it("visit", "Keeps the booked time", self.quote)
        self.s["details"]["preferred_time"] = slot_words(self.case["slot"]["day"], self.case["slot"]["window"], "en")
        self.line("kept", slot=self.words(self.case["slot"]))
        self.next_detail()

    async def decline(self, why: str = "Did not want this slot") -> None:
        self.s |= {"choice": "decline", "reason": why}
        if why != SLOT_WENT:  # that is our news to them, not something they said
            self.state_it("visit", why, self.quote)
        self.finish("offer_declined")

    async def _let_go(self) -> None:
        """Drop a held slot. An accepted one stays until the call is over."""
        self.s["offer"] = None
        async with self.pool.connection() as conn, conn.transaction():
            await board.lock_case(conn, self.case["id"])
            await board.release_holds(conn, self.case["id"])

    def next_detail(self) -> None:
        self.s |= {"wrong_keys": 0, "unclear": 0}
        for detail in DETAILS:
            if not self.s["details"].get(detail) and detail not in self.s["skipped"]:
                slots = {"appliance": appliance_words(self.case["appliance"], self.lang)} if detail == "problem" else {}
                return self.ask(detail, f"ask_{detail}", **slots)
        if self.s["choice"] == "keep" and not self.s["details"].get("preferred_time") and "best_time" not in self.s["skipped"]:
            return self.ask("best_time", "menu_best_time", slot=self.words(self.case["slot"]))
        self.finish()

    def finish(self, farewell: str = "goodbye") -> None:
        """End the call. If they asked something in the same breath, the answer comes first and the goodbye after it."""
        self.ask("nothing")
        self.s["ended"] = True
        if self.s["question"]:
            self.s["farewell"] = farewell
        else:
            self.line(farewell)

    def to_human(self, kind: str, reason: str, quote: str | None, key: str, **flags: bool) -> None:
        """The visit itself needs a person. The call ends and nothing is given up."""
        self.s["human"] = {"kind": kind, "reason": reason, "quote": quote, "urgent": False, "do_not_phone": False, **flags}
        self.s["ended"] = True
        self.ask("nothing")
        self.line(key)

    async def side_task(self, kind: str, reason: str, quote: str | None) -> None:
        """Something for a person to do that does not hold up the visit."""
        async with self.pool.connection() as conn:
            await records.add_task(conn, self.case["id"], kind, reason, quote, blocking=False)
        self.note("task", reason)

    # --- keys and taps -------------------------------------------------------------------------------------------

    async def key(self, digit: str) -> None:
        meaning = self.key_moves().get(digit)
        if meaning:
            self.s |= {"wrong_keys": 0, "unclear": 0}
            return await meaning()
        self.s["wrong_keys"] += 1
        self.note("wrong_key", f"{digit} was not one of the choices")
        if self.s["wrong_keys"] >= 2 and self.s["choice"] not in (*SETTLED, "cancel"):
            if self.case["purpose"] == "offer":
                return await self.decline("Two wrong keys, no clear yes")
            return self.to_human("wrong_key", "Pressed a wrong key twice", self.quote, "too_many_wrong")
        self.line("wrong_key")
        self.s["speak"] = True

    def key_moves(self) -> dict:
        menu = {"1": self.confirm, "2": self.cancel, "3": self.another_time}
        moves = {
            "take_slot": {"1": self.accept, "2": self.keep_old, "3": self.another_time},
            "take_offer": {"1": self.accept, "2": self.decline},
            "change_or_cancel": {"1": self.another_time, "2": self.cancel},
            "after_cancel": {"3": self.another_time},
        }.get(self.s["awaiting"])
        if moves is None:
            moves = menu if self.s["awaiting"] in ("menu", "best_time") or opening_keys_work(self.s) else {}
        return moves

    # --- speech -----------------------------------------------------------------------------------------

    async def speech(self, u: Understanding | None) -> None:
        """Turn what the models understood into a move. Code checks every quote and makes every choice."""
        text = self.s["event"]["value"]
        self.s |= {"spoke": True, "question": None}
        if u is None:
            await self.side_task("details", "Speech could not be understood, check the words", text)
            self.line("keys_only" if MENUS[self.s["awaiting"]] else "ask_again")  # no key says what is wrong with the AC
            return await self._miss(say=False)

        real = {f: getattr(u, f) for f in ("problem", "landmark", "appliance", "question", "danger", "do_not_call")}
        real = {f: q for f, q in real.items() if q and quote_is_real(q.quote, text)}
        if "danger" in real:
            self.danger(real["danger"].quote)
            if "do_not_call" in real:
                await self.also_block(real["do_not_call"].quote)
            return
        if "do_not_call" in real:
            return await self.do_not_call(real["do_not_call"].quote)

        learned = [d for d in DETAILS if d in real]
        for detail in learned:
            self.s["details"][detail] = real[detail].value
            self.state_it(detail, real[detail].value, real[detail].quote)
        if "appliance" in real and real["appliance"].value.lower().replace(" ", "_") not in (self.case["appliance"], "other"):
            await self.side_task("details", f"Spoke about a different appliance: {real['appliance'].value}", real["appliance"].quote)
        if "question" in real:
            self.s["question"] = real["question"].model_dump()

        wish = None
        if u.time and quote_is_real(u.time.quote, text):
            wish = u.time.model_dump() | {"outside": time_windows(text) == []}  # "8 at night" is a time, just not one of ours
            if not (wish["windows"] or wish["day"] or wish["outside"]):
                wish = None
        if await self._intent(u, wish):
            return
        if learned and self.s["awaiting"] in (*DETAILS, "nothing"):
            return self.next_detail()
        if learned or self.s["question"]:
            self.s["speak"] = True  # repeat the open question after the answer
            return
        await self._miss()

    async def _intent(self, u: Understanding, wish: dict | None) -> bool:
        """The part of speech that touches the visit. True when it was dealt with."""
        awaiting, intent, soft = self.s["awaiting"], u.visit_intent, u.commitment == "soft"
        yes = u.answer == "yes" or intent == "confirm"
        if self.case["purpose"] == "offer":
            return await self._offer_intent(u, wish, yes, soft)
        if awaiting == "take_slot" and not (wish and self._new_wish(wish)):
            return await self._slot_intent(u, wish, yes, soft)
        if wish and self._confirms_booked_time(u, wish, soft):
            wish = None  # "yes, come tomorrow" names the time they already have: a yes, not a wish

        if intent == "cannot_make_it" and wish and self._is_their_time(wish):
            # "I cannot do 10 to 12" names the time they do NOT want.
            days = wish["windows"] or WINDOWS
            self.s["declined"] += [[wish["day"] or self.their_slot["day"], w] for w in days]
            wish = None
        if awaiting == "after_cancel" and not wish:
            if intent == "confirm":
                await self._keep_after_all(soft)
            elif intent == "change_time":
                await self.another_time()
            elif intent in ("cancel", "cannot_make_it") or not self.s["question"]:
                self.finish()
            else:
                return False
            return True

        if intent == "cancel":
            await (self.cannot_make_it() if soft else self.cancel())
        elif wish and self._new_wish(wish):
            if intent == "cannot_make_it":
                self._rule_out_current()
            await self.propose(wish, other=intent == "change_time" or awaiting in ("time", "change_or_cancel"))
        elif intent == "cannot_make_it":
            await (self._miss() if awaiting == "change_or_cancel" else self.cannot_make_it())
        elif awaiting == "best_time" and (yes or wish) and u.answer != "no" and not soft:
            self.best_time()
        elif intent == "change_time" and wish:  # they named the time they already have
            return False
        elif intent == "change_time" or (awaiting == "best_time" and u.answer == "no"):
            await (self._miss() if awaiting == "time" else self.another_time())
        elif awaiting == "menu" and intent == "none" and u.answer == "no":  # "is this time all right?" "no"
            await self.cannot_make_it()
        elif awaiting == "menu" and yes:
            await (self._firm("firm_confirm") if soft else self.confirm())
        elif awaiting in ("change_or_cancel", "time") and intent == "confirm" and not soft:
            await self.confirm()
        else:
            return False
        return True

    async def _offer_intent(self, u: Understanding, wish: dict | None, yes: bool, soft: bool) -> bool:
        """A waiting customer: take the slot, refuse it, or take back a yes."""
        against = u.answer != "yes" and u.visit_intent in ("cancel", "cannot_make_it", "change_time")
        if self.s["awaiting"] != "take_offer":  # they already said yes
            if not against:
                return False
            if soft:
                self.ask("take_offer", "firm_yes_offer", slot=self.words(self.s["offer"]))
            else:
                await self.decline("Took back the yes")
        elif u.answer == "no" or against:
            await self.decline()
        elif yes and wish and not _fits(wish, self.s["offer"]):  # "yes, but come in the morning" is not a yes to 2 to 4
            await self._firm("firm_yes_offer")
        elif yes and not soft:
            await self.accept()
        elif yes or soft:
            await self._firm("firm_yes_offer")
        else:
            return False
        return True

    async def _slot_intent(self, u: Understanding, wish: dict | None, yes: bool, soft: bool) -> bool:
        """An answer to "press 1 to take this time"."""
        booked = self.s["offer"].get("current")  # the time on the table is the one they already have
        if u.visit_intent == "cancel" and not soft:
            await self.cancel()
        elif u.visit_intent == "confirm" and u.answer == "no" and not soft:  # "no, come as booked"
            await self.keep_old()
        elif u.answer == "no" or (u.answer != "yes" and u.visit_intent == "cannot_make_it"):
            await self.another_time()
        elif not soft and (u.answer == "yes" or (yes and booked)):
            await self.accept()
        elif yes or soft or wish:  # "4 to 6" alone may be a yes: ask once, and take it if they repeat it
            repeated = wish and not soft and self.s["ask"]["key"] == "firm_yes"
            await (self.accept() if repeated else self._firm("firm_yes"))
        elif u.visit_intent == "change_time":
            await self.another_time()
        else:
            return False
        return True

    async def _keep_after_all(self, soft: bool) -> None:
        if not soft:
            return await self.confirm()
        self.s["choice"] = "open"
        self.ask("menu", "firm_confirm", slot=self.words(self.case["slot"]))

    def _confirms_booked_time(self, u: Understanding, wish: dict, soft: bool) -> bool:
        awaiting = self.s["awaiting"]
        if not _fits(wish, self.case["slot"]) or u.answer == "no" or self.s["choice"] in ("move", "take"):
            return False
        if awaiting == "menu":
            return u.visit_intent == "confirm" or (u.visit_intent == "none" and u.answer == "yes")
        return u.visit_intent == "confirm" and not soft and awaiting in ("after_cancel", "change_or_cancel", "time")

    def _is_their_time(self, wish: dict) -> bool:
        return _fits(wish, self.their_slot)

    def _new_wish(self, wish: dict) -> bool:
        """False when the time they mention is simply the one already on the table or already agreed."""
        table = self.s["offer"] if self.s["awaiting"] == "take_slot" or self.s["choice"] in ("move", "take") else self.case["slot"]
        if self.s["awaiting"] in ("menu", "time", "change_or_cancel", "after_cancel") or not table:
            return True
        return not _fits(wish, table)

    async def _firm(self, key: str) -> None:
        self.s["unclear"] += 1
        if self.s["unclear"] >= 3:
            return await self._give_up()
        slot = self.s["offer"] or self.case["slot"]
        self.ask(self.s["awaiting"], key, slot=self.words(slot))

    async def _miss(self, say: bool = True) -> None:
        self.s["unclear"] += 1
        awaiting = self.s["awaiting"]
        if self.s["unclear"] >= 2 and (awaiting in DETAILS or awaiting == "best_time"):
            self.s["skipped"].append(awaiting)
            await self.side_task("details", f"Missing detail: {awaiting.replace('_', ' ')}", self.s["event"]["value"])
            return self.next_detail()
        if self.s["unclear"] >= 3 or (self.s["unclear"] >= 2 and awaiting not in ("take_slot", "take_offer")):
            return await self._give_up()
        if say:
            self.line("ask_again")
        self.s["speak"] = True

    async def _give_up(self) -> None:
        if self.case["purpose"] == "offer":
            return await self.decline("No clear yes")
        self.to_human("unclear", "Could not get a clear answer", self.quote, "unclear_end")

    # --- never wait for a model with these ----------------------------------------------------------------

    def danger(self, quote: str) -> None:
        self.state_it("danger", "Safety risk reported", quote)
        self.to_human("danger", "Possible danger at the customer's home. Call now.", quote, "safety", urgent=True)

    async def also_block(self, quote: str) -> None:
        """Danger and "do not call me" in one breath: the danger goes first, and the number is blocked too."""
        async with self.pool.connection() as conn:
            await records.block_number(conn, self.case["id"], quote)
        self.s["human"]["do_not_phone"] = True

    async def do_not_call(self, quote: str) -> None:
        self.state_it("contact", "Do not call again", quote)
        async with self.pool.connection() as conn:
            await records.block_number(conn, self.case["id"], quote)
        self.to_human("do_not_call", "Asked us not to call. Visit is not cancelled.", quote, "do_not_call", do_not_phone=True)


def _closeness(slot: Slot, windows: list[int], day: str | None) -> tuple:
    """Right day and time, then a near time that day, then the right time another day, then the rest."""
    right_day = slot.day == (day or "tomorrow")
    distance = min((abs(slot.window - w) for w in windows), default=0)
    tier = (0 if distance == 0 else 1 if distance <= 2 else 3) if right_day else (2 if distance == 0 else 4)
    return tier, distance, slot.day != "tomorrow", slot.window


def _fits(wish: dict, slot: dict, *, any_time: bool = True) -> bool:
    """`any_time`: naming no time of day means any time that day. A time we do not visit at fits nothing."""
    if wish.get("outside") or wish["day"] not in (None, slot["day"]):
        return False
    return slot["window"] in wish["windows"] if wish["windows"] else any_time


def _wish_text(wish: dict) -> str:
    times = " or ".join(f"{w % 12 or 12} to {(w + 2) % 12 or 12}" for w in wish["windows"])
    day = {"tomorrow": "tomorrow", "day_after": "the day after tomorrow", "later": "a later day", None: ""}[wish["day"]]
    if wish.get("outside"):
        times = "a time when we do not visit"
    return "Wants " + (", ".join(part for part in (times, day) if part) or "another time")
