"""Tests run on their own databases, with a scripted stand-in for the models. They cost nothing."""

import os
import uuid

import psycopg
import pytest

from pakka.contracts import Event, FaqAnswer, Quoted, Reading, Review, SecondRead, TimeWish, Understanding
from pakka.engine import Engine
from pakka.settings import Settings

os.environ["LANGSMITH_TRACING"] = "false"  # test calls do not belong in LangSmith

ADMIN = "postgresql://pakka:pakka@127.0.0.1:55433/pakka"


def means(text: str, **fields) -> Understanding:
    """What Haiku would return for `text`. Plain strings become quoted fields."""
    empty = ("appliance", "problem", "landmark", "time", "question", "danger", "do_not_call")
    base = {"language": "en", "visit_intent": "none", "answer": "none", "commitment": "none"} | dict.fromkeys(empty)
    for key in ("appliance", "problem", "landmark", "question", "danger", "do_not_call"):
        if isinstance(fields.get(key), str):
            fields[key] = Quoted(value=fields[key], quote=text)
    if "windows" in fields or "day" in fields:
        fields["time"] = TimeWish(quote=text, day=fields.pop("day", None), windows=fields.pop("windows", []))
    return Understanding(**base | fields)


class ScriptedBrain:
    """Understands exactly the sentences a test teaches it. Anything else means nothing."""

    def __init__(self) -> None:
        self.known: dict[str, Understanding] = {}
        self.second: str | None = "same"  # "same" agrees with the case; None = unavailable
        self.down = False
        self.expect = "keep"
        self.labels = Review(why="not_home", mood="fine", unsure=0.1, repeated=0.1, wants_person=0.1)

    def learn(self, text: str, **fields) -> str:
        self.known[text] = means(text, **fields)
        return text

    async def understand(self, text, ctx):
        if self.down:
            return Reading(by="none", understanding=None)
        return Reading(by="haiku", understanding=self.known.get(text, means(text)))

    async def talk(self, goal, heard, ctx):
        return None if self.down else {"ack": "Okay.", "problem": "What is wrong with it?", "landmark": "Any landmark near you?"}[goal]

    async def read_again(self, transcript, ctx, choice):
        if self.second is None or self.down:
            return None
        return SecondRead(outcome=self.expect if self.second == "same" else self.second, quote="")

    async def review(self, transcript):
        return None if self.down else self.labels

    async def answer_faq(self, question, lang):
        return FaqAnswer(entry_id="final_repair_cost", text="A person will tell you the cost.", needs_human=True)


@pytest.fixture(scope="session")
def test_db():
    name = f"pakka_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")
    yield name
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture(scope="session")
async def _engine(test_db):
    settings = Settings(database_url=ADMIN.rsplit("/", 1)[0] + f"/{test_db}", mongo_db=test_db)

    async def brain(_pool):
        return ScriptedBrain()

    engine = Engine(settings, brain)
    await engine.open()
    yield engine
    await engine._mongo.drop_database(test_db)
    await engine.close()


class Caller:
    """Plays one customer."""

    def __init__(self, engine: Engine, case_id: str) -> None:
        self.engine, self.case_id, self.n = engine, case_id, 0

    async def do(self, kind: str, value: str = "") -> dict:
        self.n += 1
        return await self.engine.send(self.case_id, Event(event_id=uuid.uuid4().hex, type=kind, value=value))

    async def start(self):
        return await self.do("start")

    async def press(self, key: str):
        return await self.do("key", key)

    async def say(self, text: str):
        return await self.do("speech", text)

    async def write(self, kind: str, value: str, message_id: int | None = None) -> dict:
        """In WhatsApp: tap a button (key), type (speech), or share a location."""
        event = Event(event_id=uuid.uuid4().hex, type=kind, value=value, channel="whatsapp", message_id=message_id)
        return await self.engine.send(self.case_id, event)

    async def hang_up(self):
        return await self.do("hangup")


@pytest.fixture
async def engine(_engine):
    await _engine.reset()
    b = _engine.brain
    b.__init__()
    return _engine


@pytest.fixture
def call(engine):
    async def _call(visit: str) -> Caller:
        caller = Caller(engine, await engine.new_call(visit))
        await caller.start()
        return caller

    return _call


@pytest.fixture
def sql(engine):
    async def _sql(query: str, *args):
        async with engine.pool.connection() as conn:
            return await (await conn.execute(query, args)).fetchall()

    return _sql
