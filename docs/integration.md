# Connecting Pakka to the dispatch platform

The platform already owns customers and visits. Pakka makes the reminder calls and sends back what each customer decided.

```mermaid
flowchart LR
  P["Dispatch platform"] -->|"visits, webhooks in"| A["Pakka API"]
  A --> D[("Pakka database")]
  D --> W["Worker and outbox"]
  W -->|"visit changes, webhooks out"| P
  W -->|"checked before each dial"| T["Phone line"]
  T --> C["Customer"]
  A --> H["Human desk"]
```

## APIs

| Call | Offered by | Purpose |
|---|---|---|
| `GET /visits?date=` | Platform | Fetch tomorrow's visits before calling starts |
| `PATCH /visits/{id}` | Platform | Write a result, with the version number we read |
| `POST /campaigns` | Pakka | Start the reminder calls for a day |
| `GET /schedule?date=` | Pakka | Read the schedule, with a reason for each row |

## Webhooks

- **Platform to Pakka:** `visit.updated`, `visit.cancelled`
- **Messaging provider to Pakka:** a WhatsApp tap, text or location, handled like a key press in the same case
- **Pakka to platform:** `visit.confirmed`, `visit.moved`, `visit.cancelled`, `slot.filled`, `case.needs_human`

Both sides check the signature and refuse old timestamps, save the message, reply "received" (2xx) at once and work on it
afterwards. An event id that was already saved is ignored, so a repeat changes nothing.

## Who owns which data

| Data | Owner | The other side |
|---|---|---|
| Customers, visits, technicians, working hours, waiting list | Platform | Pakka keeps a working copy |
| Published schedule | Platform | Pakka holds slots during calls and proposes changes |
| Cases, call responses, messages, offers, human tasks, transcripts, FAQ | Pakka | Platform sees results only |
| Do-not-call list | Shared | A block on either side counts |

**Who wins a conflict?** Every visit has a version number. If the platform changed the visit during our call, our write is
refused. Nothing is overwritten, and a person decides.

## When something fails

| Problem | What happens |
|---|---|
| A write or webhook fails | Retry with longer waits. After the last try it goes to a "dead-letter" list for a person. |
| A message was lost | A nightly comparison of both systems lists every difference. |
| Platform is down | Live calls finish and results wait in the outbox. No new calls start on old data. |
| Busy, no answer, voicemail | Save the reason, retry once after 45 minutes or more. Then keep the slot and tell a person. |
| Phone provider error (5xx) | It is not the customer's "no answer". Pause dialling, alert a person, try again later. |
| Pakka restarts mid-call | The attempt was saved before dialling, so nobody is called twice. A silent call goes to a person. |

## Before every dial

Check the do-not-call list and calling hours (10 am to 7 pm) again. "Do not call me" blocks the number at once, but does not
cancel the visit.

**Still open:** India has rules for automated calls, including which number series a business may use. Which one fits a small
repair firm must be confirmed with the telecom operator before any real customer is called.
