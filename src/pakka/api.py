"""The HTTP door: the page, the voice agent and the tests all use these few routes."""

import asyncio
import hmac
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Literal

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from livekit import api as livekit
from pydantic import BaseModel, Field

from pakka.ai.brain import LiveBrain
from pakka.ai.faq import load_faq
from pakka.contracts import LONGEST, Event
from pakka.engine import Engine, Refused, as_line
from pakka.settings import ROOT, get_settings
from pakka.store import read

STILL_HERE_S = 3  # an empty line this often while a model is thinking


async def live_brain(pool):
    await load_faq(pool)
    brain = LiveBrain(pool)
    await brain.warm_up()
    return brain


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = engine = Engine(get_settings(), live_brain)
    await engine.open()
    worker = asyncio.create_task(engine.work())
    yield
    worker.cancel()
    await engine.close()


app = FastAPI(title="Pakka", lifespan=lifespan, docs_url=None, redoc_url=None)


class NewCall(BaseModel):
    visit_id: str


class Resolution(BaseModel):
    action: Literal["keep", "move", "free", "done"]
    note: str = Field(default="", max_length=300)
    day: Literal["tomorrow", "day_after"] | None = None
    window: Literal[10, 12, 14, 16] | None = None


class FromWhatsApp(BaseModel):
    """What the customer did in WhatsApp. A webhook from a real provider would be turned into this."""

    event_id: str = Field(min_length=1, max_length=70)
    type: Literal["tap", "text", "location"]
    value: str = Field(min_length=1, max_length=LONGEST)
    message_id: int | None = None


class Typed(BaseModel):
    event_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=300)


class Correction(BaseModel):
    field: Literal["why", "mood"]
    value: str


@app.middleware("http")
async def only_with_key(request: Request, call_next):
    key = get_settings().api_key
    given = request.headers.get("X-Pakka-Key", "")
    if key and request.url.path.startswith("/api/") and not hmac.compare_digest(given.encode(), key.encode()):
        return JSONResponse({"error": "Not allowed."}, 401)
    return await call_next(request)


@app.exception_handler(Refused)
async def refused(_: Request, error: Refused) -> JSONResponse:
    return JSONResponse({"error": str(error)}, 409)


@app.exception_handler(KeyError)
async def not_found(_: Request, error: KeyError) -> JSONResponse:
    return JSONResponse({"error": "Not found."}, 404)


@app.exception_handler(RequestValidationError)
async def malformed(_: Request, error: RequestValidationError) -> JSONResponse:
    too_long = any(e["type"] == "string_too_long" for e in error.errors())
    return JSONResponse({"error": "That text is too long." if too_long else "Something in this request is missing or wrong."}, 422)


def engine(request: Request) -> Engine:
    return request.app.state.engine


@app.get("/health")
async def health() -> dict:
    return {"ok": True}


@app.get("/api/board")
async def get_board(request: Request) -> dict:
    async with engine(request).pool.connection() as conn:
        return await read.board_view(conn, bool(get_settings().livekit_url))


@app.get("/api/calls")
async def get_calls(request: Request) -> dict:
    async with engine(request).pool.connection() as conn:
        return await read.calls_view(conn)


@app.get("/api/data")
async def get_data(request: Request) -> dict:
    async with engine(request).pool.connection() as conn:
        return await read.data_view(conn, engine(request).mongo)


@app.post("/api/calls")
async def new_call(body: NewCall, request: Request) -> dict:
    return {"case_id": await engine(request).new_call(body.visit_id)}


@app.get("/api/cases/{case_id}")
async def get_case(case_id: str, request: Request) -> dict:
    return await engine(request).view(case_id)


@app.post("/api/cases/{case_id}/events")
async def post_event(case_id: str, event: Event, request: Request):
    e = engine(request)
    await e.count_turn(case_id, event)
    if "ndjson" not in request.headers.get("accept", ""):
        return await e.send(case_id, event)
    stream = e.handle(case_id, event)
    coming = asyncio.ensure_future(anext(stream, None))
    await asyncio.wait({coming}, timeout=STILL_HERE_S)
    if coming.done():
        coming.result()  # so a refusal is still a proper 4xx answer

    async def lines() -> AsyncIterator[str]:
        nonlocal coming
        while True:
            await asyncio.wait({coming}, timeout=STILL_HERE_S)
            if not coming.done():
                yield "\n"  # a slow model is not a broken line: the voice must not apologise and hang up
            elif item := coming.result():
                yield as_line(item)
                coming = asyncio.ensure_future(anext(stream, None))
            else:
                return

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.post("/api/cases/{case_id}/messages")
async def from_whatsapp(case_id: str, body: FromWhatsApp, request: Request) -> dict:
    kind = {"tap": "key", "text": "speech", "location": "location"}[body.type]
    event = Event(event_id=body.event_id, type=kind, value=body.value, channel="whatsapp", message_id=body.message_id)
    await engine(request).count_turn(case_id, event)
    return await engine(request).send(case_id, event)


@app.post("/api/cases/{case_id}/takeover")
async def take_over(case_id: str, request: Request) -> dict:
    done = await engine(request).send(case_id, Event(event_id=f"takeover-{os.urandom(6).hex()}", type="takeover"))
    return {"view": done["view"]}


@app.post("/api/cases/{case_id}/say")
async def say(case_id: str, body: Typed, request: Request) -> dict:
    await engine(request).say(case_id, body.event_id, body.text)
    return {"view": await engine(request).view(case_id)}


@app.post("/api/cases/{case_id}/disposition")
async def correct(case_id: str, body: Correction, request: Request) -> dict:
    await engine(request).correct(case_id, body.field, body.value)
    return {"view": await engine(request).view(case_id)}


@app.post("/api/cases/{case_id}/voice")
async def join_by_voice(case_id: str, request: Request) -> dict:
    """A browser microphone joins a private room, and the voice agent is sent to the same room."""
    s = get_settings()
    if not s.livekit_url:
        raise Refused("Voice is not set up here.")
    view = await engine(request).view(case_id)
    if view["status"] in ("paused", "finished"):
        raise Refused("This call is already finished.")
    async with engine(request).pool.connection() as conn:
        case = await (await conn.execute("SELECT room FROM cases WHERE id = %s", (case_id,))).fetchone()
    if case["room"] and view["status"] == "live" and view["channel"] == "call":  # two voices would talk over each other
        raise Refused("This call already has a voice. Hang up there first.")
    room = f"pakka-{case_id}-{os.urandom(4).hex()}"  # saved when the voice agent in it starts the call
    agent = livekit.RoomAgentDispatch(agent_name=s.voice_agent_name, metadata=json.dumps({"case_id": case_id}))
    token = (
        livekit.AccessToken(s.livekit_api_key, s.livekit_api_secret)
        .with_identity(f"customer-{os.urandom(3).hex()}")
        .with_ttl(timedelta(minutes=10))
        .with_grants(livekit.VideoGrants(room_join=True, room=room))
        .with_room_config(livekit.RoomConfiguration(agents=[agent], empty_timeout=30, max_participants=3))
    )
    return {"url": s.livekit_url, "token": token.to_jwt(), "room": room}


@app.post("/api/tasks/{task_id}/resolve")
async def resolve(task_id: int, body: Resolution, request: Request) -> dict:
    e = engine(request)
    case_id = await e.resolve(task_id, body.action, body.note, body.day, body.window)
    return {"ok": True, "view": await e.view(case_id)}


@app.post("/api/day/close")
async def close_day(request: Request) -> dict:
    return {"report": await engine(request).close_day()}


@app.post("/api/day/reset")
async def reset_day(request: Request) -> dict:
    await engine(request).reset()
    return {"ok": True}


@app.post("/api/day/play")
async def play(request: Request) -> dict:
    return {"played": await engine(request).play_the_rest()}


app.mount("/", StaticFiles(directory=ROOT / "web", html=True, check_dir=False))


def main() -> None:
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")))
