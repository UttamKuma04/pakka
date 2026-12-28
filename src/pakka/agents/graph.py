"""The LangGraph graph: three agents, one shared state, and a pause for a person.

route -> calling agent                         keys, taps, shared locations and unanswered calls, code only
      -> listen -> (acknowledge + understand)  the detail agent: Sarvam talks while Jev, or else Haiku, reads
                -> act -> faq -> ask           code decides the move, RAG answers questions
      -> safety                                danger or "do not call me", never waits for a model
      -> decision agent: read again -> commit -> dispatch
                -> hand over -> human desk (interrupt) -> commit
      -> close day
"""

import time
from collections.abc import Awaitable, Callable

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from psycopg_pool import AsyncConnectionPool

from pakka.agents import decision
from pakka.agents.dialogue import Turn
from pakka.agents.state import CaseState
from pakka.ai.phrases import find_danger, find_do_not_call
from pakka.contracts import Brain, Reading, Understanding
from pakka.settings import Settings
from pakka.store import records
from pakka.store.board import SlotGone


def build_graph(pool: AsyncConnectionPool, mongo, brain: Brain, settings: Settings, saver: BaseCheckpointSaver,
                close_day: Callable[[], Awaitable[dict]]):  # fmt: skip
    def turn(state: CaseState) -> Turn:
        return Turn(state, pool, brain, settings)

    # --- calling agent: plain code, so it works when every model is down ---------------------------------

    async def calling_agent(state: CaseState) -> dict:
        t, event = turn(state), state["event"]
        if event["type"] == "start":
            reconnected = t.s["opened"] == t.case["attempt"]
            await (t.speak_question() if reconnected else t.open_call())
        elif event["type"] == "key":
            tapped = event["channel"] == "whatsapp"
            t.hear(f"[tapped: {t.button_label}]" if tapped else f"[pressed {event['value']}: {t.key_label}]", "tap" if tapped else "key")
            await t.key(event["value"])
            await t.speak_question()
        elif event["type"] == "location":
            t.hear(f"[shared location: {event['value']}]", "location")
            t.location()
            await t.speak_question()
        elif event["type"] == "takeover":
            t.to_human("takeover", "A person took over the call", None, "person_here")
        elif event["type"] == "no_answer":
            await _no_answer(t)
        return t.changes()

    # --- detail agent -----------------------------------------------------------------------------------

    async def listen(state: CaseState) -> dict:
        t = turn(state)
        t.hear(state["event"]["value"], _spoken_by(state))
        t.s |= {"understanding": None, "question": None}
        return t.changes()

    async def acknowledge(state: CaseState) -> dict:
        t, began = turn(state), time.perf_counter()
        if t.written:  # "ji, achha" is for the ear
            return {}
        text = await brain.talk("ack", state["event"]["value"], t.context())
        if text:
            t.say(text, "sarvam")
        return {"transcript": t.said, "timings": {"talk_ms": _ms(began)}}

    async def understand(state: CaseState) -> dict:
        began = time.perf_counter()
        reading = await brain.understand(state["event"]["value"], turn(state).context())
        return {
            "understanding": reading.understanding and reading.understanding.model_dump(),
            "timings": {"understand_ms": _ms(began)},
            "readings": [_record(state, reading, _ms(began))],
        }

    async def act(state: CaseState) -> dict:
        t = turn(state)
        await t.speech(Understanding(**state["understanding"]) if state["understanding"] else None)
        if t.s["human"] and (q := t.s["question"]):  # a person calls anyway, so they answer this too
            await t.side_task("question", f"Customer asked: {q['value']}", q["quote"])
            t.s["question"] = None
        return t.changes()

    async def faq(state: CaseState) -> dict:
        """RAG. Says the stored answer, or honestly that there is none and creates a task."""
        t, q = turn(state), state["question"]
        answer = await brain.answer_faq(q["quote"], t.lang)
        t.say(answer.text)
        t.note("faq", f"Read from the FAQ: {answer.entry_id.replace('_', ' ')}" if answer.entry_id else "No answer in the FAQ")
        if answer.needs_human:
            kind = "price" if answer.entry_id == "final_repair_cost" else "question"
            await t.side_task(kind, f"Customer asked: {q['value']}", q["quote"])
        t.s |= {"question": None}
        if t.s["ended"]:
            t.line(t.s["farewell"] or "goodbye")
        return t.changes()

    async def ask(state: CaseState) -> dict:
        t = turn(state)
        if t.s["speak"]:
            await t.speak_question()
        return t.changes()

    async def safety(state: CaseState) -> dict:
        t, words, began = turn(state), state["event"]["value"], time.perf_counter()
        t.hear(words, _spoken_by(state))
        t.s["spoke"] = True
        danger = find_danger(words)
        if danger:
            t.danger(words)
        if quote := find_do_not_call(words, state["event"]["channel"]):
            await (t.do_not_call(words) if not danger else t.also_block(quote))
        found = {"danger": danger, "do_not_call": quote}
        reading = {"turn": state["event"].get("turn", 0), "by": "rule", "ms": _ms(began), "sure": None, "read": found}
        return t.changes() | {"readings": [reading]}

    # --- decision agent ---------------------------------------------------------------------------------

    async def read_again(state: CaseState) -> dict:
        t = turn(state)
        decision.settle_hangup(t)
        await decision.read_again(t, state["transcript"])
        return t.changes()

    async def hand_over(state: CaseState) -> dict:
        t = turn(state)
        await decision.hand_over(t, state["transcript"])
        return t.changes()

    async def human_desk(state: CaseState) -> dict:
        """The graph stops here until a person answers, even across restarts."""
        answer = interrupt({"case": state["case"]["id"], **state["human"]})
        t = turn(state)
        offer_call = t.case["purpose"] == "offer"
        meaning = {"keep": "take", "free": "decline"} if offer_call else {"keep": "keep", "move": "move", "free": "cancel"}
        t.s |= {"by_human": answer, "choice": meaning[answer["action"]]}
        if answer.get("slot"):
            t.s["offer"] = answer["slot"]
        decided = {"keep": "book them in" if offer_call else "keep the visit", "move": "move the visit", "free": "free the slot"}
        t.note("human", f"Our team decided: {decided[answer['action']]}")
        return t.changes()

    async def commit(state: CaseState) -> dict:
        t = turn(state)
        try:
            await decision.commit(t, state["transcript"])
        except SlotGone:  # nothing was written. They were told yes, so a person must call.
            t = turn(state)
            why = "Said yes, but that time can no longer be given. Agree another time."
            t.s |= {
                "slot_lost": True,
                "human": decision.for_person("slot_gone", why) | {"kind": (t.s["human"] or {}).get("kind", "slot_gone")},
            }
        return t.changes()

    async def dispatch(state: CaseState) -> dict:
        """Offer a freed slot to one waiting customer. If this is lost, the worker does it from the outbox."""
        await records.work_outbox(pool, mongo)
        return {}

    async def close(state: CaseState) -> dict:
        report = await close_day()
        return {"decisions": [{"step": "close_day", "text": f"{report['total']} customers accounted for"}]}

    # --- edges ------------------------------------------------------------------------------------------

    def route(state: CaseState) -> str:
        event = state["event"]
        if event["type"] == "close_day":
            return "close_day"
        if event["type"] == "hangup":
            return "read_again"
        if event["type"] != "speech":
            return "calling_agent"
        return "safety" if find_danger(event["value"]) or find_do_not_call(event["value"], event["channel"]) else "listen"

    def after_turn(state: CaseState) -> str:
        return "read_again" if state["ended"] else END

    def after_act(state: CaseState) -> str:
        if state["question"]:
            return "faq"
        return "read_again" if state["ended"] else "ask"

    def after_faq(state: CaseState) -> str:
        return "read_again" if state["ended"] else "ask"

    def after_commit(state: CaseState) -> str:
        return "hand_over" if state["slot_lost"] else "dispatch"

    def after_reading(state: CaseState) -> str:
        return "hand_over" if state["human"] else "commit"

    g = StateGraph(CaseState)
    for name, node in {
        "calling_agent": calling_agent, "listen": listen, "acknowledge": acknowledge, "understand": understand, "act": act,
        "faq": faq, "ask": ask, "safety": safety, "read_again": read_again, "hand_over": hand_over, "human_desk": human_desk,
        "commit": commit, "dispatch": dispatch, "close_day": close,
    }.items():  # fmt: skip
        g.add_node(name, node)
    g.add_conditional_edges(START, route, ["calling_agent", "listen", "safety", "read_again", "close_day"])
    g.add_edge("listen", "acknowledge")
    g.add_edge("listen", "understand")
    g.add_edge(["acknowledge", "understand"], "act")
    g.add_conditional_edges("act", after_act, ["read_again", "faq", "ask"])
    g.add_conditional_edges("faq", after_faq, ["read_again", "ask"])
    g.add_edge("ask", END)
    g.add_conditional_edges("calling_agent", after_turn, ["read_again", END])
    g.add_edge("safety", "read_again")
    g.add_conditional_edges("read_again", after_reading, ["hand_over", "commit"])
    g.add_edge("hand_over", "human_desk")
    g.add_edge("human_desk", "commit")
    g.add_conditional_edges("commit", after_commit, ["dispatch", "hand_over"])
    g.add_edge("dispatch", END)
    g.add_edge("close_day", END)
    return g.compile(checkpointer=saver, name="pakka")


def _spoken_by(state: CaseState) -> str:
    return "text" if state["event"]["channel"] == "whatsapp" else "speech"


def _record(state: CaseState, reading: Reading, ms: int) -> dict:
    """What the page shows under "How this was decided", and what the next version is trained on."""
    read = reading.understanding and reading.understanding.model_dump(exclude={"language", "appliance"})
    return {"turn": state["event"].get("turn", 0), "by": reading.by, "ms": ms, "sure": reading.sure, "read": read}


async def _no_answer(t: Turn) -> None:
    """One retry for a reminder, none for an offer. A slot is never given away because nobody picked up."""
    why = t.s["event"]["value"] or "no answer"
    closing = why == decision.DAY_CLOSED
    not_rung = {
        decision.DAY_CLOSED: "The day closed before this call",
        decision.BLOCKED: "Not called: this number asked for no more calls",
    }
    t.note("no_answer", not_rung.get(why, f"Attempt {t.case['attempt']}: {why}"))
    if t.case["purpose"] == "offer" and t.s["choice"] != "take":
        never_asked = {decision.DAY_CLOSED: "The day closed before we called", decision.BLOCKED: "Asked us not to call"}
        t.s |= {"choice": "decline", "ended": True, "reason": never_asked.get(why, f"Offer call: {why}")}
    elif closing:
        t.s |= {"ended": True, "human": decision.for_person("no_answer", "Not reached before the day closed")}
    elif t.written:
        t.note("no_answer", "They are answering in WhatsApp, so the conversation goes on there")
    elif t.s["choice"]:
        t.s["ended"] = True  # like a hang-up: what they already chose counts
    elif t.case["attempt"] >= 2:
        t.s |= {"ended": True, "human": decision.for_person("no_answer", f"Did not answer twice ({why})")}
    else:
        await t.missed_call()


def _ms(began: float) -> int:
    return round((time.perf_counter() - began) * 1000)
