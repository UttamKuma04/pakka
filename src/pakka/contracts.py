"""The shapes every part of Pakka agrees on: events in, words out, and what the models may return."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

Lang = Literal["en", "hi", "hinglish"]
WINDOWS = (10, 12, 14, 16)  # start hours; each window lasts two hours
LONGEST = 4000  # letters in one turn; a long story must not be refused, there may be a danger in it
APPLIANCES = ("ac", "fridge", "washing_machine", "microwave")

# What the customer has just been asked. Keys and words are always read against this.
Awaiting = Literal[
    "menu",  # 1 confirm, 2 cancel, 3 reschedule
    "after_cancel",  # a notice: 3 if they meant to change the time
    "change_or_cancel",  # 1 another time, 2 cancel
    "time",  # which time would suit
    "take_slot",  # 1 take it, 2 keep the old time, 3 another time
    "take_offer",  # waiting-list offer: 1 take it, 2 no thanks
    "problem",
    "landmark",
    "best_time",  # is the booked time still best (same keys as the menu)
    "nothing",
]

# What the customer wants done with the visit. "open" = being changed, not settled yet.
Choice = Literal["keep", "move", "cancel", "open", "take", "decline"]


class Event(BaseModel):
    """Something the customer did, on the phone or in WhatsApp. Both go through the same rules."""

    event_id: str = Field(min_length=1, max_length=80)
    type: Literal["start", "key", "speech", "location", "no_answer", "hangup", "takeover"]
    value: str = Field(default="", max_length=LONGEST)  # the key, the words, the place, or the no-answer reason
    channel: Literal["call", "whatsapp"] = "call"
    message_id: int | None = None  # the WhatsApp message whose button was tapped
    room: str = Field(default="", max_length=120)  # with "start": the LiveKit room of the voice that is calling


class Say(BaseModel):
    text: str
    by: Literal["code", "sarvam"]
    lang: Lang


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Quoted(Strict):
    value: str = Field(description="Short English version, a few words")
    quote: str = Field(description="The customer's exact words, copied from this turn")


class TimeWish(Strict):
    quote: str = Field(description="The customer's exact words about time")
    day: Literal["tomorrow", "day_after", "later"] | None = Field(
        description="tomorrow = the day of the visit; null if they did not say a day"
    )
    windows: list[Literal[10, 12, 14, 16]] = Field(
        description="Start hours of every 2-hour window that fits the words; empty if no time of day was given"
    )


class Understanding(Strict):
    """What one spoken turn means. Every field is required; null / 'none' when it was not said."""

    language: Lang
    visit_intent: Literal["confirm", "cancel", "cannot_make_it", "change_time", "none"]
    answer: Literal["yes", "no", "none"] = Field(description="Reply to the question just asked")
    commitment: Literal["firm", "soft", "none"] = Field(description="soft = maybe, perhaps, dekhte hain")
    appliance: Quoted | None
    problem: Quoted | None
    landmark: Quoted | None
    time: TimeWish | None
    question: Quoted | None
    danger: Quoted | None = Field(description="Smoke, burning smell, sparks, shock, gas, fire")
    do_not_call: Quoted | None


class Reading(BaseModel):
    """An understanding, and who made it. None = nobody could read the words; the caller falls back to keys."""

    by: Literal["rule", "jev", "haiku", "none"]
    understanding: Understanding | None
    sure: float | None = None  # only Jev gives a probability


WHY = ("not_home", "already_fixed", "too_costly", "went_elsewhere", "other", "not_said", "not_clear")
MOOD = ("fine", "worried", "annoyed", "not_clear")


class Review(BaseModel):
    """What a finished call tells us beyond its result. The numbers are probabilities."""

    why: Literal[WHY]
    mood: Literal[MOOD]
    unsure: float
    repeated: float
    wants_person: float


class SecondRead(Strict):
    """A fresh reading of the whole call, asked a different question."""

    outcome: Literal["keep", "move", "cancel", "take", "decline", "unclear"]
    quote: str = Field(description="The customer's words or key press that settle it")


class FaqAnswer(BaseModel):
    entry_id: str | None  # None = we do not have the answer
    text: str  # what to say, already in the customer's language
    needs_human: bool


class Heard(BaseModel):
    who: Literal["customer", "pakka"]
    text: str


class TurnContext(BaseModel):
    """What the models are told about the call. Facts come from the database, never from a model."""

    lang: Lang
    awaiting: Awaiting
    question_asked: str
    customer_name: str
    appliance: str
    current_slot: str  # e.g. "tomorrow, 10 to 12"
    offered_slot: str | None = None
    purpose: Literal["reminder", "offer"] = "reminder"
    history: list[Heard] = []


class Brain(Protocol):
    async def understand(self, text: str, ctx: TurnContext) -> Reading:
        """Jev, and Haiku when Jev is not sure."""

    async def talk(self, goal: Literal["ack", "problem", "landmark"], heard: str, ctx: TurnContext) -> str | None:
        """Sarvam. None = slow, down, or it tried to state a time, price or booking."""

    async def read_again(self, transcript: list[Heard], ctx: TurnContext, choice: str) -> SecondRead | None:
        """An independent look at the whole call before `choice` is carried out. None = unavailable."""

    async def review(self, transcript: list[Heard]) -> Review | None:
        """Jev, after the call. None = unavailable."""

    async def answer_faq(self, question: str, lang: Lang) -> FaqAnswer:
        """RAG. Never raises: no answer becomes entry_id=None, needs_human=True."""
