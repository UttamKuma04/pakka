# How one call moves through the graph

```mermaid
flowchart TD
  E["<b>One event</b><br/>key, speech, WhatsApp tap, location,<br/>no answer, hang-up"] --> R{"Danger or<br/>do not call?"}
  R -->|"yes"| SF["<b>Safety</b><br/>fixed words, task for a person"]
  R -->|"key, tap, location,<br/>no answer"| CA["<b>Calling agent</b><br/>code only"]
  R -->|"speech"| SA

  subgraph DA["Detail agent"]
    SA["Sarvam talks"] ~~~ JE
    JE["Jev reads<br/>closed questions, 0.3 s"] -->|"not sure"| HA["Haiku reads<br/>with exact quotes"]
    JE -->|"sure"| CO["<b>Code decides the next step</b><br/>checks quotes and the board"]
    HA --> CO
    CO -->|"a question"| FQ["Stored answer (RAG)"]
  end
  R --> JE

  CA --> N{"Is the<br/>call over?"}
  CO --> N
  FQ --> N
  N -->|"no: reply, save, wait"| E

  subgraph DE["Decision agent"]
    D1["Read the whole call again"] -->|"agrees"| D2["<b>Commit</b><br/>one transaction"]
    D1 -->|"unclear"| HD["<b>Human desk</b><br/>graph pauses"]
    HD -->|"keep, move, free"| D2
  end
  N -->|"yes"| D1
  SF --> HD
  D2 -->|"slot freed"| O["Offer it to one waiting customer:<br/>a new call, same graph"]
  D2 --> L["WhatsApp confirmation,<br/>call labels by Jev"]
```

1. **Calling agent** is plain code, so confirm and cancel work even if every model is down.
2. **Detail agent** runs Sarvam (talks) beside the readers: Jev first, Haiku only when Jev is not sure. Code then decides.
3. **Safety and FAQ** speak stored words only. No model can clear a danger report or state a price.
4. **Decision agent** reads the call again, writes the result in one transaction, then offers any freed slot.
5. **Human desk** pauses the graph when the visit is undecided, or when a person takes over a live call.
6. **WhatsApp** taps and locations enter at the top like any key press, so the same rules apply on every channel.
7. **Close the day** ends open offers and writes the final schedule: one result and one reason per customer.
