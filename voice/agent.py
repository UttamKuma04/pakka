"""Pakka's voice: hears the customer, tells the Pakka API, says what comes back. It decides nothing.

uv run agent.py dev      # register with LiveKit and wait to be dispatched
"""

import asyncio
import contextlib
import json
import logging
import os
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from livekit import rtc
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, JobProcess, StopResponse, cli, llm
from livekit.agents.voice import ConversationItemAddedEvent, SpeechHandle, UserStateChangedEvent, room_io
from livekit.plugins import cartesia, deepgram, silero

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
logger = logging.getLogger("pakka.voice")

VOICE_MODEL = "sonic-3.6-2026-08-27"  # pinned, so the voice cannot change under us
VOICE_ID = "a81fccdc-5595-4dfc-ae76-4de6a515b8a2"
KEYTERMS = [
    "AC", "fridge", "washing machine", "microwave", "cooling", "compressor", "gas leak", "burning smell",
    "sparking", "reschedule", "cancel", "confirm", "mandir", "gurudwara", "masjid", "petrol pump",
    "metro station", "chowk", "gali", "flyover", "society", "ke paas", "ke saamne",
]  # fmt: skip

STT_ENDPOINTING_MS = 100  # the plugin's 25 ms lost number words in noise
TURN_END_S = 0.9  # Deepgram's last words arrive up to 0.8 s after speech; ending sooner splits a turn in two
SILENCE_S = 40  # nobody speaks or presses a key for this long after our line: hang up. Sharing a location takes a while
MAX_CALL_S = 300
MAX_HELD_S = 900  # the same, once a person from the team has taken over
INBOX = "pakka.inbox"  # what the API tells us about: a tap in WhatsApp, or a person's words
LONGEST = 4000  # letters in one turn that the API takes
API_SLOW_S = 8  # longest wait for the next line of a reply
JOIN_TIMEOUT_S = 60

USE_KEYS = {"text": "Sorry, I could not take that in. Please use the keys.", "by": "code", "lang": "en"}
SORRY = {
    "text": "Sorry, we are having a problem. A person from our team will call you.",
    "by": "code",
    "lang": "en",
}


class ApiDown(Exception):
    """The Pakka API was too slow, unreachable, or broke off its reply twice."""


class NotTaken(Exception):
    """The API is fine but refused this one event, for example because the day's limit for spoken turns is reached."""


class PakkaApi:
    def __init__(self, client: httpx.AsyncClient, case_id: str, room: str = "") -> None:
        self._client = client
        self.room = room
        self._path = f"/api/cases/{case_id}/events"

    async def send(self, kind: str, value: str = "", **extra: str) -> AsyncIterator[dict[str, Any]]:
        """Post one event and yield each reply line as it arrives, ending with {"done": ...}.

        A broken reply is asked for once more with the same event_id, which the API answers with the
        same reply; lines already passed on are skipped. A slow API is not retried: the customer is waiting.
        """
        event = {"event_id": str(uuid.uuid4()), "type": kind, "value": value[:LONGEST], **extra}
        passed_on = 0
        for last_try in (False, True):
            try:
                async with self._client.stream("POST", self._path, json=event) as reply:
                    if 400 <= reply.status_code < 500:
                        raise NotTaken(reply.status_code)
                    reply.raise_for_status()
                    count = 0
                    async for line in reply.aiter_lines():
                        if not line.strip():
                            continue
                        count += 1
                        if count <= passed_on:
                            continue
                        message = json.loads(line)
                        passed_on = count
                        yield message
                        if "done" in message:
                            return
                raise httpx.RemoteProtocolError("the reply ended without a done line")
            except (httpx.HTTPError, ValueError) as error:
                if last_try or isinstance(error, httpx.TimeoutException):
                    raise ApiDown(type(error).__name__) from error


class Call:
    """One call. Everything heard joins a queue and is handled one at a time, in order."""

    def __init__(
        self,
        api: PakkaApi,
        session: AgentSession,
        voices: dict[str, cartesia.TTS],
        publish: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        self.ended = False  # the API has finished the case
        self.held = False  # a person has the call: we only read out what they type
        self.ended_by_us = ""  # why we hang up; empty when the customer did
        self._failed = False
        self.publish = publish
        self._api, self._session, self._voices = api, session, voices
        self._events: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue()
        self._last_line: SpeechHandle | None = None
        self._worker = asyncio.create_task(self._work())

    def add(self, kind: str, value: str = "") -> None:
        self._events.put_nowait((kind, value))

    def key(self, digit: str) -> None:
        """A key press is an answer, so whatever is being said stops."""
        with contextlib.suppress(RuntimeError):  # the session is already closing
            self._session.interrupt()
        self.add("key", digit)

    def told(self, message: dict[str, Any]) -> None:
        """Something happened outside this phone line and is already saved. Say what comes with it."""
        self.held = message["held"]
        if message["says"]:
            with contextlib.suppress(RuntimeError):
                self._session.interrupt()
        self._events.put_nowait(("told", message))

    async def close(self) -> None:
        """Finish what was heard, then report the hang-up unless the case is already finished."""
        self._events.put_nowait(None)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._worker, 15)
        if not self.ended:
            try:
                async for _ in self._api.send("hangup", self.ended_by_us):
                    pass
            except (ApiDown, NotTaken) as error:
                logger.error("hangup not saved: %s", error)

    async def _work(self) -> None:
        while (event := await self._events.get()) is not None:
            await self._turn(*event)
            if (self.ended or self._failed) and self._events.empty():
                await self._finish_speaking()
                if self._events.empty():
                    await self.publish({"ended": True})
                    self._session.shutdown()

    async def _turn(self, kind: str, value: Any) -> None:
        if kind == "told":
            lines = []
            for say in value["says"]:
                self._speak(say, lines)
                await self.publish({"say": say})
            self.ended = self.ended or value["ended"]
            return
        started, first_line_ms = time.perf_counter(), None
        lines: list[SpeechHandle] = []
        extra = {"room": self._api.room} if kind == "start" else {}
        try:
            async for message in self._api.send(kind, value, **extra):
                first_line_ms = first_line_ms or _ms_since(started)
                if say := message.get("say"):
                    self._speak(say, lines)
                    await self.publish({"say": say})
                elif done := message.get("done"):
                    self.ended = self.ended or done["ended"]
                    await self.publish({"view": done["view"]})
        except (ApiDown, NotTaken) as error:
            logger.error("event failed type=%s error=%s %s", kind, type(error).__name__, error)
            if isinstance(error, NotTaken) and kind != "start":  # the call itself goes on
                self._speak(USE_KEYS, lines)
                await self.publish({"say": USE_KEYS})
            elif not self._failed:
                self._failed = True
                self.ended_by_us = "call broke"
                self.ended = isinstance(
                    error, NotTaken
                )  # this call may not start, or another voice has it: nothing to hang up
                self._speak(SORRY, lines)
                await self.publish({"say": SORRY})
        logger.info(
            "turn type=%s api_first_line_ms=%s api_total_ms=%s", kind, first_line_ms, _ms_since(started)
        )

    def _speak(self, say: dict[str, Any], lines: list[SpeechHandle]) -> None:
        """Queue one line. If the customer talks over it, the lines queued behind it are dropped too."""
        try:
            handle = self._session.say(say["text"], audio=self._audio(say), add_to_chat_ctx=False)
        except RuntimeError:  # the customer has gone; their words still reach the API
            return
        lines.append(handle)
        handle.add_done_callback(lambda h: [line.interrupt() for line in lines] if h.interrupted else None)
        self._last_line = handle

    async def _audio(self, say: dict[str, Any]) -> AsyncIterator[rtc.AudioFrame]:
        """Synthesised when its turn to play comes, in the line's own language."""
        voice = self._voices["en" if say["lang"] == "en" else "hi"]
        started, first = time.perf_counter(), True
        async with voice.synthesize(say["text"]) as audio:
            async for chunk in audio:
                if first:
                    logger.info("line by=%s tts_first_byte_ms=%s", say["by"], _ms_since(started))
                    first = False
                yield chunk.frame

    async def _finish_speaking(self) -> None:
        """Let the goodbye play out. If the customer talked over it, wait for those words as well."""
        if self._last_line is None:
            return
        await self._last_line.wait_for_playout()
        if self._last_line.interrupted:
            while self._session.user_state == "speaking":
                await asyncio.sleep(0.1)
            await asyncio.sleep(TURN_END_S + 0.5)


class Ears(Agent):
    """Hands each finished turn to the call. There is no model here to reply."""

    def __init__(self, call: Call) -> None:
        super().__init__(instructions="")
        self._call = call

    async def on_user_turn_completed(self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage) -> None:
        delay = new_message.metrics.get("transcription_delay")
        logger.info("heard transcript_delay_ms=%s", round(delay * 1000) if delay is not None else None)
        if text := new_message.text_content:
            self._call.add("speech", text)
            await self._call.publish({"heard": text})
        raise StopResponse


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def build_session(vad: silero.VAD) -> AgentSession:
    return AgentSession(
        stt=deepgram.STT(
            model="nova-3", language="multi", endpointing_ms=STT_ENDPOINTING_MS, keyterm=KEYTERMS
        ),
        vad=vad,
        turn_handling={"turn_detection": "vad", "endpointing": {"min_delay": TURN_END_S}},
        user_away_timeout=SILENCE_S,
    )


def build_voices() -> dict[str, cartesia.TTS]:
    return {
        lang: cartesia.TTS(model=VOICE_MODEL, voice=VOICE_ID, language=lang, word_timestamps=False)
        for lang in ("en", "hi")
    }


def build_client() -> httpx.AsyncClient:
    headers = {"Accept": "application/x-ndjson"}
    if key := os.getenv("PAKKA_API_KEY"):
        headers["X-Pakka-Key"] = key
    return httpx.AsyncClient(
        base_url=os.getenv("PAKKA_API_URL", "http://127.0.0.1:8000"),
        headers=headers,
        timeout=httpx.Timeout(API_SLOW_S, connect=3),
    )


def prewarm(process: JobProcess) -> None:
    process.userdata["vad"] = silero.VAD.load()


# A closing job may still be saving the last words, so it gets longer than the default 10 s.
# One spare process waits for the next call; the default of 10 would fill a small server's memory.
server = AgentServer(setup_fnc=prewarm, shutdown_process_timeout=40, num_idle_processes=1)


# A named agent joins only the rooms it is dispatched to; this LiveKit project has other apps in it.
@server.rtc_session(agent_name=os.getenv("VOICE_AGENT_NAME") or "pakka-voice")
async def entrypoint(ctx: JobContext) -> None:
    case_id = json.loads(ctx.job.metadata)["case_id"]
    try:
        customer = await asyncio.wait_for(ctx.wait_for_participant(), JOIN_TIMEOUT_S)
    except TimeoutError:
        await ctx.delete_room()
        ctx.shutdown(reason="nobody joined")
        return

    async def publish(message: dict[str, Any]) -> None:
        """Show the web page what is happening. The call goes on without it."""
        if not ctx.room.isconnected():
            return
        try:
            await ctx.room.local_participant.send_text(json.dumps(message), topic="pakka")
        except ConnectionError as error:
            logger.warning("publish failed: %s", error)

    client = build_client()
    session = build_session(ctx.proc.userdata["vad"])
    call = Call(PakkaApi(client, case_id, ctx.room.name), session, build_voices(), publish)

    async def close() -> None:
        await call.close()
        await client.aclose()

    ctx.add_shutdown_callback(close)

    def on_item(event: ConversationItemAddedEvent) -> None:
        # Words cut off by the customer hanging up skip on_user_turn_completed and arrive only here.
        if isinstance(event.item, llm.ChatMessage) and event.item.role == "user" and event.item.text_content:
            call.add("speech", event.item.text_content)

    def hang_up(why: str) -> None:
        call.ended_by_us = why
        session.shutdown()

    def on_user_state(event: UserStateChangedEvent) -> None:
        if event.new_state == "away" and not call.held:
            logger.info("silent for %s s, hanging up", SILENCE_S)
            hang_up("line went silent")

    session.on("conversation_item_added", on_item)
    session.on("user_state_changed", on_user_state)

    await session.start(
        Ears(call),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            participant_identity=customer.identity,
            text_input=False,
            text_output=False,
            delete_room_on_close=True,
        ),
    )
    loop = asyncio.get_running_loop()
    loop.call_later(MAX_CALL_S, lambda: call.held or hang_up("call too long"))
    loop.call_later(MAX_HELD_S, hang_up, "call too long")

    def on_data(packet: rtc.DataPacket) -> None:
        if (
            packet.topic == INBOX and packet.participant is None
        ):  # from the server; a participant could be anybody
            call.told(json.loads(packet.data))

    ctx.room.on("data_received", on_data)
    call.add("start")
    ctx.room.on("sip_dtmf_received", lambda event: call.key(event.digit))


if __name__ == "__main__":
    cli.run_app(server)
