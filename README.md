# Pakka

*Pakka* (पक्का) means "sure, final". A reminder call usually counts a key press. Pakka counts a promise.

A home-repair company has 10 visits tomorrow, 3 technicians and 4 people waiting for a slot. Pakka calls each customer,
understands what they press, say or tap in WhatsApp (Hindi, English or a mix), fixes tomorrow's schedule, offers freed
slots to people who are waiting, and gives anything unclear or unsafe to a person, with a one-line reason each time.

**One idea runs through it: models listen and talk, code decides.** Sarvam speaks short natural replies. Jev labels plain
sentences in about 0.3 seconds, and Claude Haiku reads the harder ones and must quote the customer's own words. Plain code
checks all of it against the board, then decides. So no model can book a slot, state a price or clear a danger report.

| Look here | For |
|---|---|
| [Live page](https://pakka.storeos-storefront.workers.dev) | Try a call by keypad, text or microphone. Everybody shares one demo day; **Demo** resets it |
| [Flow diagram](docs/flow.md) ([PDF](docs/flow.pdf)) | How one call moves through the agents |
| [Results of the 8 test cases](results/cases.md) | Full conversations with the real models |
| LangSmith traces: [successful](https://aws.smith.langchain.com/public/93778b54-5168-41b0-b1a2-bc38df109dab/r), [failed](https://aws.smith.langchain.com/public/9b636898-8eb4-459e-b99d-7886536d30b7/r), [the failed call goes on](https://aws.smith.langchain.com/public/3cbb0c93-e01c-4bee-a973-a2743f6a6607/r) | Whole calls, step by step |
| [Integration design](docs/integration.pdf) | One page: joining an existing dispatch platform |
| [Fine-tuning samples](data/finetune.jsonl) | 10 examples in JSONL |
| [Voice agent](voice/README.md), [Hosting](deploy/README.md) | Microphone calls, and putting it online |

## Run it

Needs Docker and [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env            # add ANTHROPIC_API_KEY and SARVAM_API_KEY
docker compose up -d            # Postgres and MongoDB, on their own ports
uv run pakka-api                # http://localhost:8000
```

The first start also downloads a small embedding model. Open the page and call anyone, then answer as the customer: use the
keypad, type, or tap in WhatsApp. **Test cases** plays the eight cases for you. `TYPESAFE_API_KEY` turns Jev on; without it
Haiku reads every sentence. To answer with a microphone, add the voice keys and also run `cd voice && uv run agent.py dev`.

```bash
uv run pytest                          # no keys needed, but both databases must run
uv run python scripts/run_cases.py     # the 8 cases with the real models; writes results/
uv run python scripts/make_traces.py   # one successful and one failed trace in LangSmith
uv run python scripts/measure_jev.py   # Jev on 108 labelled sentences; costs less than one US cent
```

Tests use a scripted stand-in for the models, so they check our logic, not the models. The scripts use the real models.

## The three agents

| Agent | What it does | Made of |
|---|---|---|
| **Calling** | Opening line, keys 1, 2, 3, wrong keys, no answer | Code only: works even if every model is down |
| **Detail** | Turns free speech into JSON: problem, landmark, preferred time | Sarvam talks while Jev, then Haiku if needed, reads. Then code |
| **Decision** | Final result, fills freed slots, sends unclear or unsafe cases to a person | Code. A model reads the call a second time and can only stop a decision, never make one |

The rules that matter most:

- **The latest firm words win.** "1", then "Actually, I will not be home" strikes out the yes. The old answer stays visible.
- **"Maybe" is not a yes.** A vague time gets one real free slot offered. Only a clear yes books it.
- **An old slot is given up only after the call.** Until then the customer still has it.
- **Danger and "do not call me" are caught by code** before any model runs. "Do not call me" does not cancel the visit.
- **A freed slot goes to whoever has the fewest other times**, then to whoever has waited longest. They are asked, not told.

**Tracing (LangSmith).** With `LANGSMITH_API_KEY` set, every turn is traced: each graph step, model call and search. Set
`LANGSMITH_ENDPOINT` to the address of your region. `make_traces.py` plays one whole call that works, and the same call again
while the database connection is really cut as the result is saved. The hang-up is then sent once more: the call goes on from
its last saved step, and the freed slot is offered only once.

LangGraph holds each call as a thread saved in Postgres, so a restart loses nothing, and a human decision simply resumes
the paused graph. LangChain wraps both models, the prompts and the retriever.

**Prices and questions (RAG).** 25 stored answers sit in Postgres with pgvector. Search finds the closest few, a model picks one
or none, and code reads out the stored answer. If none fits, the customer is told a person will call.

## Who reads a sentence

| Step | Reader | Used for |
|---|---|---|
| 1 | Word lists in code | Danger and "do not call me", before any model |
| 2 | Jev | Closed questions with a probability: confirm, cancel, another time, how sure, a question, danger |
| 3 | Haiku | Whatever Jev is not sure of, and whatever needs exact words: the problem, the landmark, mixed sentences |

Jev cannot write text, so it can never invent any. It is used in four places: reading a turn, picking the stored answer, the
second reading of a call, and the labels after it. On 28 new sentences it read 18 correctly, passed 10 on to Haiku and got none
wrong. That is a small test, written by us.

## One conversation, many channels

A WhatsApp tap, a shared location and a spoken word are all the same thing here: one event in one case, saved first, handled
once, one at a time.

- **During a call,** Pakka asks for the location in WhatsApp. When the customer shares it, the call goes on by itself.
- **After a missed call,** the same three choices arrive as buttons, and the whole visit can be settled there.
- **After the call,** a written confirmation arrives. "Something changed" goes to a person. It never changes a booking by itself.
- **A person can take over a live call,** type what Pakka should say, and decide. The paused graph goes on from their answer.
- **After every call,** labels say why a visit was cancelled or moved and how the customer sounded. A person can correct them, and both
  versions are kept.

## Where the data lives, and why

**PostgreSQL holds what must be true**: customers, visits, technicians, waiting list, call responses, schedule. These need
rules that cannot be broken and changes that happen together or not at all. **MongoDB holds what was said**: one document per
call with the transcript, extracted JSON and decision log. Its shape differs from call to call, and it is read as a whole.
If MongoDB is down, calls still work and the records are written later from an outbox table.

**The same slot cannot be booked twice**, because the database refuses it. This is the primary key of the schedule
([full schema](db/schema.sql)):

```sql
PRIMARY KEY (technician_id, day, window_start)
```

Tomorrow's schedule by technician ([queries/schedule.sql](queries/schedule.sql)):

```bash
docker compose exec -T postgres psql -U pakka < queries/schedule.sql
```

Cases sent to a person ([queries/human_cases.js](queries/human_cases.js)):

```bash
docker compose exec -T mongo mongosh --quiet pakka < queries/human_cases.js
```

One saved document: [results/sample_call.json](results/sample_call.json). The page **How it decides** shows both
queries live.

## When things go wrong

| What happens | What Pakka does |
|---|---|
| Jev is slow, down or out of credit | Haiku reads instead |
| Haiku is slow or down | Says sorry, asks for a key press. Keys never need a model |
| Sarvam is slow or down | Speaks a fixed line instead |
| The same event arrives twice | Sends back the saved reply. Nothing happens twice |
| An old WhatsApp button is pressed | It is refused. Only the newest question counts |
| Danger is mentioned after the call | The safety words are still said, an SMS goes out and an urgent task opens |
| A freed slot is taken before the next person picks up | It is checked just before it is read out. They are told, and stay on the waiting list |
| The next person for a freed slot is busy with another offer | The slot waits, and they are asked as soon as that call ends |
| A person takes over while a slot is being offered | The slot stays reserved for that customer for 30 minutes. After that somebody else can take it |
| MongoDB is down | Calls go on. The records are written when it is back |
| The server stops in the middle of a turn | Continues from the last saved step |
| Two calls want the same slot | One gets it. The other is told and offered the next one |
| The two readings of a call disagree | The slot is kept and a person decides |

Each of these has a test in [tests/](tests).

## Honest limits

- All customers are mock data, and there is no real phone line yet: calls happen on the web page, by text or microphone.
- WhatsApp and SMS are simulated on the page. No message leaves the computer. There is no email, because the customer data has none.
- The 8 cases were run once each with the real models. That shows they work, not how often they would fail.
- Haiku's reading takes about 1 to 3 seconds. Sarvam's short reply fills the gap, but it is not instant.
- Danger is caught by a hand-written word list, Jev and Haiku. An unusual phrase that all three miss would not raise the alarm.
- "Two hours per visit" is fixed, and travel time between areas is not considered.
