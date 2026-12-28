// Cases sent to a human, newest first: who, why, and the customer's own words.
db.calls.find(
  { sent_to_human: true },
  {
    customer: 1,
    purpose: 1,
    appliance: 1,
    status: 1,
    result: 1,
    reason: 1,
    tasks: 1,
    "statements.text": 1,
    "statements.quote": 1,
    "statements.status": 1,
    updated_at: 1,
  }
).sort({ updated_at: -1 });
