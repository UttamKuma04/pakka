# Pakka voice

Ears and mouth for Pakka. Deepgram hears, the Pakka API decides, Cartesia speaks. There is no language
model and no database here, so the keypad, the web page and the phone all follow the same rules.

```
customer speaks -> Deepgram -> POST /api/cases/{id}/events -> each {"say"} line -> Cartesia -> customer
customer presses a key -> stops the current line -> the same POST
```

- **One event at a time.** Words and keys join a queue, so a reply is never mixed with the next one.
- **No dead air.** Each reply line is spoken as it arrives: the acknowledgement plays while the rest is worked out.
- **Dispatch by name only.** The agent joins a room only when a token or a dispatch names `VOICE_AGENT_NAME`,
  with metadata `{"case_id": "..."}`.
- **News from outside the call.** When the customer taps in WhatsApp, or a person takes over, the API saves it and tells the
  room on topic `pakka.inbox`. The agent only speaks what comes with it. It listens to the server, not to participants.
- **Ending.** A finished case plays its goodbye, then closes the room. If the customer leaves, is silent for
  40 seconds, or reaches 5 minutes, the words already heard are sent first, then one `hangup`. While a person has the
  call, silence does not end it and the limit is 15 minutes.
- **API trouble.** A broken reply is asked for once more with the same `event_id`. After 8 seconds of nothing,
  or a second failure, a fixed apology plays and the call ends.

## Run

```
uv sync
uv run agent.py dev     # reads ../.env
uv run pytest
```

| Variable | Default |
|---|---|
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | required (LiveKit Cloud sets them itself) |
| `DEEPGRAM_API_KEY`, `CARTESIA_API_KEY` | required |
| `PAKKA_API_URL` | `http://127.0.0.1:8000` |
| `PAKKA_API_KEY` | empty; must equal the API's `API_KEY` when that is set |
| `VOICE_AGENT_NAME` | `pakka-voice` |

## What the web page receives

Text streams on topic `pakka` (`room.registerTextStreamHandler("pakka", ...)`), one JSON object each:
`{"heard": text}`, `{"say": Say}`, `{"view": View}`, `{"ended": true}`. For keys during a voice call, use
`room.localParticipant.publishDtmf(code, digit)`.

## Settings that came from earlier measurements

- Deepgram endpointing is 100 ms; at the plugin's 25 ms, number words were lost in noise.
- A turn ends after 0.9 s of silence. Shorter waits split one sentence into two turns.
- The voice model is a dated snapshot, so it does not change without us.

Logs hold timings per turn. The customer's words are not logged at info level (`dev` mode also prints
LiveKit's debug logs, which do contain them; `start` does not).
