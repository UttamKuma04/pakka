-- PostgreSQL holds what must be true: who, when, which technician, and what is still owed to whom.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE customers (
  id text PRIMARY KEY,
  name text NOT NULL,
  phone text NOT NULL UNIQUE,
  lang text NOT NULL CHECK (lang IN ('en', 'hi', 'hinglish')),
  area text NOT NULL
);

CREATE TABLE technicians (id text PRIMARY KEY, name text NOT NULL);
CREATE TABLE technician_skills (
  technician_id text REFERENCES technicians, appliance text, PRIMARY KEY (technician_id, appliance)
);

-- Two-hour windows. Locking a row here is how two writers take turns on the same window.
CREATE TABLE windows (day date, window_start int CHECK (window_start IN (10, 12, 14, 16)), PRIMARY KEY (day, window_start));
CREATE TABLE technician_windows (
  technician_id text REFERENCES technicians, day date, window_start int,
  open_reason text,  -- why nobody has this time, once we have looked for somebody
  PRIMARY KEY (technician_id, day, window_start),
  FOREIGN KEY (day, window_start) REFERENCES windows
);

CREATE TABLE visits (
  id text PRIMARY KEY,
  customer_id text NOT NULL REFERENCES customers,
  appliance text NOT NULL,
  booked_for date NOT NULL,  -- the day it was first booked for
  source text NOT NULL DEFAULT 'booking' CHECK (source IN ('booking', 'waiting_list')),
  status text NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'confirmed', 'moved', 'cancelled', 'unconfirmed', 'filled')),
  problem text, landmark text, preferred_time text,
  first_window int, first_technician text,  -- the slot it was booked with, so a move can be shown as before and after
  version int NOT NULL DEFAULT 1
);

CREATE TABLE waiting_list (
  id text PRIMARY KEY,
  customer_id text NOT NULL REFERENCES customers,
  appliance text NOT NULL,
  windows int[] NOT NULL,
  waiting_since timestamptz NOT NULL,
  status text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'filled'))
);

-- One case per customer conversation (reminder or waiting-list offer). Its id is the LangGraph thread.
CREATE TABLE cases (
  id text PRIMARY KEY,
  purpose text NOT NULL CHECK (purpose IN ('reminder', 'offer')),
  visit_id text REFERENCES visits,
  waiting_id text REFERENCES waiting_list,
  status text NOT NULL DEFAULT 'ready' CHECK (status IN ('ready', 'live', 'retry', 'paused', 'finished')),
  attempt int NOT NULL DEFAULT 1,
  result text,
  reason text,
  sent_to_human boolean NOT NULL DEFAULT false,
  channel text NOT NULL DEFAULT 'call' CHECK (channel IN ('call', 'whatsapp')),  -- where the conversation is now
  with_person boolean NOT NULL DEFAULT false,  -- somebody from the team took over the live call
  room text,  -- the LiveKit room, so a tap on WhatsApp can reach the voice that is talking
  created_at timestamptz NOT NULL DEFAULT now(),
  last_event_at timestamptz NOT NULL DEFAULT now(),
  retry_at timestamptz,
  finished_at timestamptz
);

-- The schedule. The primary key is the rule "the same technician slot cannot be booked twice".
CREATE TABLE schedule (
  technician_id text NOT NULL,
  day date NOT NULL,
  window_start int NOT NULL,
  state text NOT NULL CHECK (state IN ('held', 'accepted', 'booked')),
  appliance text NOT NULL,
  visit_id text REFERENCES visits,
  case_id text REFERENCES cases,
  expires_at timestamptz,
  reason text NOT NULL DEFAULT '',
  quote text,
  PRIMARY KEY (technician_id, day, window_start),
  FOREIGN KEY (technician_id, day, window_start) REFERENCES technician_windows,
  CHECK ((state = 'booked') = (visit_id IS NOT NULL)),
  CHECK ((state = 'held') = (expires_at IS NOT NULL))
);
CREATE UNIQUE INDEX one_booking_per_visit ON schedule (visit_id) WHERE state = 'booked';

CREATE TABLE call_attempts (
  case_id text REFERENCES cases, attempt int, outcome text NOT NULL DEFAULT 'ringing',
  started_at timestamptz NOT NULL DEFAULT now(), ended_at timestamptz,
  PRIMARY KEY (case_id, attempt)
);

-- Every key, sentence and unanswered ring, saved before anything acts on it.
CREATE TABLE call_responses (
  event_id text PRIMARY KEY,
  case_id text NOT NULL REFERENCES cases,
  attempt int NOT NULL,
  type text NOT NULL,
  value text NOT NULL,
  channel text NOT NULL DEFAULT 'call',
  meaning text,  -- what it meant on the menu at that moment, or wrong_key
  read_by text CHECK (read_by IN ('rule', 'jev', 'haiku', 'none')), read_ms int, sure real,  -- who understood the words
  reply jsonb,
  at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- Who was asked about which freed slot, so nobody is asked twice. Only somebody who was told "just taken" can be asked again.
CREATE TABLE offers (
  case_id text PRIMARY KEY REFERENCES cases,
  freed_key text NOT NULL, waiting_id text NOT NULL REFERENCES waiting_list,
  day date NOT NULL, window_start int NOT NULL, technician_id text NOT NULL,
  result text NOT NULL DEFAULT 'asking' CHECK (result IN ('asking', 'accepted', 'declined', 'no_answer', 'with_human', 'day_closed',
                                                            'slot_gone', 'do_not_call')),
  why text NOT NULL
);
CREATE UNIQUE INDEX one_offer_at_a_time ON offers (waiting_id) WHERE result IN ('asking', 'with_human');

CREATE TABLE human_tasks (
  id bigserial PRIMARY KEY,
  case_id text NOT NULL REFERENCES cases,
  kind text NOT NULL,
  reason text NOT NULL,
  quote text,
  urgent boolean NOT NULL DEFAULT false,
  blocking boolean NOT NULL,  -- true: the visit itself is undecided and the graph is paused
  do_not_phone boolean NOT NULL DEFAULT false,
  notes jsonb NOT NULL DEFAULT '[]',
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
  resolution text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (case_id, kind)
);

-- WhatsApp and SMS, and what a person and the customer said after a person took over the call.
CREATE TABLE messages (
  id bigserial PRIMARY KEY,
  case_id text NOT NULL REFERENCES cases,
  event_id text UNIQUE,  -- set when somebody wrote it; Pakka's own messages come from the outbox
  channel text NOT NULL CHECK (channel IN ('whatsapp', 'sms', 'call')),
  sender text NOT NULL CHECK (sender IN ('pakka', 'customer', 'person')),
  text text NOT NULL,
  lang text NOT NULL,
  buttons jsonb NOT NULL DEFAULT '[]',
  wants text CHECK (wants IN ('location')),
  spoken boolean NOT NULL DEFAULT false,  -- also a line of the conversation, which went on in WhatsApp
  status text NOT NULL CHECK (status IN ('sent', 'received', 'answered', 'replaced')),
  answer text,
  at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- How a finished call went. The result itself is in cases; this is what the customer's words tell us beyond it.
CREATE TABLE dispositions (
  case_id text PRIMARY KEY REFERENCES cases,
  why text, mood text, unsure real, repeated real, wants_person real,
  model text NOT NULL,
  corrected jsonb NOT NULL DEFAULT '{}',  -- a person's answer, kept beside the model's: the difference is training data
  at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE do_not_call (phone text PRIMARY KEY, quote text NOT NULL, at timestamptz NOT NULL DEFAULT now());

-- Work promised in the same transaction as the decision: write MongoDB, offer the freed slot, send a message, label the call.
CREATE TABLE outbox (
  id bigserial PRIMARY KEY, kind text NOT NULL CHECK (kind IN ('transcript', 'dispatch', 'decision', 'message', 'review')),
  key text NOT NULL, payload jsonb NOT NULL, tries int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(), done_at timestamptz,
  UNIQUE (kind, key)
);

CREATE TABLE day_status (
  day date PRIMARY KEY, label text NOT NULL UNIQUE CHECK (label IN ('tomorrow', 'day_after')),
  closed_at timestamptz, report jsonb
);

-- RAG: the short FAQ and price list, one multilingual vector per entry.
CREATE TABLE faq (
  id text PRIMARY KEY, question text NOT NULL,
  answer_en text NOT NULL, answer_hi text NOT NULL, answer_hinglish text NOT NULL,
  needs_human boolean NOT NULL DEFAULT false, embedding vector(384) NOT NULL
);
