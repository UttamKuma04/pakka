"""The API reader and the event queue, against a fake API and a fake session. No network, no audio."""

import asyncio
import json

import httpx
import pytest
from livekit.agents import StopResponse, llm

from agent import LONGEST, SORRY, USE_KEYS, ApiDown, Call, Ears, PakkaApi

HELLO = {"say": {"text": "Hello", "by": "code", "lang": "en"}}
ACK = {"say": {"text": "Achha", "by": "sarvam", "lang": "hinglish"}}


def done(ended=False):
    return {"done": {"ended": ended, "view": {"case_id": "C1"}}}


class FakeApi:
    """Answers each request with the next scripted reply: message lists, or an exception to raise."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.events = []
        client = httpx.AsyncClient(base_url="http://pakka", transport=httpx.MockTransport(self.handle))
        self.api = PakkaApi(client, "C1")

    async def handle(self, request):
        self.events.append(json.loads(request.content))
        reply = self.replies.pop(0) if self.replies else [done()]
        if isinstance(reply, Exception):
            raise reply
        await asyncio.sleep(0.01)
        if isinstance(reply, int):
            return httpx.Response(reply, json={"error": "no"})
        return httpx.Response(200, text="\n".join(json.dumps(line) for line in reply))

    @property
    def types(self):
        return [event["type"] for event in self.events]


class FakeLine:
    def __init__(self, text):
        self.text, self.interrupted, self.callbacks = text, False, []

    def add_done_callback(self, callback):
        self.callbacks.append(callback)

    def interrupt(self):
        if not self.interrupted:
            self.interrupted = True
            for callback in self.callbacks:
                callback(self)

    async def wait_for_playout(self):
        pass


class FakeSession:
    user_state = "listening"

    def __init__(self):
        self.lines, self.interrupts, self.closed = [], 0, asyncio.Event()

    def say(self, text, *, audio, add_to_chat_ctx):
        if self.closed.is_set():
            raise RuntimeError("closed")
        self.lines.append(FakeLine(text))
        return self.lines[-1]

    def interrupt(self):
        self.interrupts += 1

    def shutdown(self):
        self.closed.set()


def make_call(fake):
    published = []

    async def publish(message):
        published.append(message)

    session = FakeSession()
    return Call(fake.api, session, {}, publish), session, published


async def read(fake):
    return [message async for message in fake.api.send("speech", "haan")]


async def test_reply_lines_arrive_in_order():
    assert await read(FakeApi([ACK, HELLO, done()])) == [ACK, HELLO, done()]


async def test_broken_reply_is_retried_with_the_same_id_and_nothing_is_repeated():
    fake = FakeApi([ACK], [ACK, HELLO, done()])
    assert await read(fake) == [ACK, HELLO, done()]
    assert fake.events[0]["event_id"] == fake.events[1]["event_id"]


async def test_unreachable_api_gives_up_after_one_retry():
    fake = FakeApi(httpx.ConnectError("no"), httpx.ConnectError("no"))
    with pytest.raises(ApiDown):
        await read(fake)
    assert len(fake.events) == 2


async def test_slow_api_is_not_retried():
    fake = FakeApi(httpx.ReadTimeout("slow"))
    with pytest.raises(ApiDown):
        await read(fake)
    assert len(fake.events) == 1


async def test_events_are_handled_one_at_a_time_and_hangup_is_sent_once():
    fake = FakeApi([HELLO, done()], [ACK, HELLO, done()], [done()])
    call, session, published = make_call(fake)
    call.add("start")
    call.add("speech", "fridge thanda nahi kar raha")
    call.key("1")
    await call.close()
    assert fake.types == ["start", "speech", "key", "hangup"]
    assert [line.text for line in session.lines] == ["Hello", "Achha", "Hello"]
    assert session.interrupts == 1
    assert published[:2] == [HELLO, {"view": {"case_id": "C1"}}]


async def test_finished_case_closes_the_session_without_a_hangup():
    fake = FakeApi([HELLO, done(ended=True)])
    call, session, published = make_call(fake)
    call.add("key", "1")
    await asyncio.wait_for(session.closed.wait(), 1)
    await call.close()
    assert fake.types == ["key"]
    assert published[-1] == {"ended": True}


async def test_api_down_says_sorry_once_and_ends():
    fake = FakeApi(httpx.ReadTimeout("slow"))
    call, session, _ = make_call(fake)
    call.add("speech", "hello")
    await asyncio.wait_for(session.closed.wait(), 1)
    await call.close()
    assert [line.text for line in session.lines] == [SORRY["text"]]
    assert fake.types == ["speech", "hangup"]


async def test_talking_over_a_line_drops_the_lines_behind_it():
    call, session, _ = make_call(FakeApi([HELLO, ACK, done()]))
    call.add("start")
    await call.close()
    session.lines[0].interrupt()
    assert session.lines[1].interrupted


async def test_words_heard_after_the_customer_left_are_still_saved():
    fake = FakeApi([ACK, done()])
    call, session, _ = make_call(fake)
    session.shutdown()
    call.add("speech", "jalne ki smell aa rahi hai")
    await call.close()
    assert fake.types == ["speech", "hangup"]
    assert fake.events[0]["value"] == "jalne ki smell aa rahi hai"


async def test_a_spoken_turn_goes_to_the_api_and_the_page_and_no_model_replies():
    fake = FakeApi()
    call, _, published = make_call(fake)
    message = llm.ChatMessage(role="user", content=["haan ji"])
    with pytest.raises(StopResponse):
        await Ears(call).on_user_turn_completed(llm.ChatContext(), message)
    await call.close()
    assert fake.events[0]["value"] == "haan ji"
    assert {"heard": "haan ji"} in published


async def test_a_message_from_the_api_is_spoken_in_turn_and_can_end_the_call():
    call, session, published = make_call(FakeApi([HELLO, done()]))
    call.add("start")
    call.told({"says": [ACK["say"]], "ended": False, "held": True})
    await asyncio.sleep(0.05)
    assert (
        [line.text for line in session.lines] == ["Hello", "Achha"]
        and call.held
        and not session.closed.is_set()
    )
    call.told({"says": [], "ended": True, "held": False})
    await asyncio.wait_for(session.closed.wait(), 1)
    await call.close()
    assert session.interrupts == 1 and published[-1] == {"ended": True}


async def test_a_refused_turn_keeps_the_call_open():
    fake = FakeApi(409, [HELLO, done()])
    call, session, _ = make_call(fake)
    call.add("speech", "a" * (LONGEST + 50))
    call.add("key", "1")
    await asyncio.sleep(0.1)
    assert [line.text for line in session.lines] == [
        USE_KEYS["text"],
        "Hello",
    ] and not session.closed.is_set()
    assert fake.types == ["speech", "key"] and len(fake.events[0]["value"]) == LONGEST
    await call.close()


async def test_a_call_that_may_not_start_ends_politely():
    call, session, _ = make_call(FakeApi(409))
    call.add("start")
    await asyncio.wait_for(session.closed.wait(), 1)
    assert session.lines[0].text == SORRY["text"]
    await call.close()


async def test_the_api_hears_who_ended_the_call_and_from_which_room():
    fake = FakeApi()
    fake.api.room = "room-1"
    call, _, _ = make_call(fake)
    call.add("start")
    call.ended_by_us = "line went silent"
    await call.close()
    assert fake.events[0]["room"] == "room-1"
    assert (fake.events[-1]["type"], fake.events[-1]["value"]) == ("hangup", "line went silent")


async def test_a_refused_start_never_hangs_up_the_other_voice():
    fake = FakeApi(409)
    call, session, _ = make_call(fake)
    call.add("start")
    await asyncio.wait_for(session.closed.wait(), 2)
    await call.close()
    assert fake.types == ["start"]
