// The eight test cases, and the player that runs their real steps against the server.

import { callLink, caseIdOf, notCalled } from "./board.js";
import { closeCall, openCall, ring, send, watchers } from "./call.js";
import { attempt, go, notify, state, update } from "./store.js";

const answer = { label: "Answer", type: "start" };
const ignore = { label: "Do not answer", type: "no_answer" };
const again = { label: "Call again", type: "redial" };
const hangUp = { label: "Hang up", type: "hangup" };
const press = (key, why = "") => ({ label: `Press ${key}${why}`, type: "key", value: key });
const speak = (text) => ({ label: `Say “${text}”`, type: "speech", value: text });

const flagged = (view, flag) => view.disposition?.flags.includes(flag) || view.tasks.some((t) => t.kind === flag);
const moved = (view) => view.result === "moved";

// `early` picks an AC or fridge visit before 2 pm: only those customers can take the one free slot.
export const TESTS = [
  {
    title: "Presses a wrong key",
    expect: "The key is refused, the menu is read again, and the visit is confirmed.",
    steps: [answer, press("7"), press("1", " to confirm"), hangUp],
    check: (view) => view.result === "confirmed",
  },
  {
    title: "Does not answer",
    expect: "One more call. Then the slot is kept and a person is told.",
    steps: [ignore, again, ignore],
    check: (view) => view.attempt === 2 && view.tasks.length > 0,
  },
  {
    title: "Says yes, then takes it back",
    expect: "The first yes is replaced. The freed slot is offered to the waiting list.",
    early: true,
    steps: [answer, press("1", " to confirm"), speak("Actually, I will not be home"), press("2", " to cancel"), hangUp],
    check: (view) => view.result === "cancelled" && view.statements.some((s) => s.status === "replaced"),
  },
  {
    title: "Gives a vague time",
    expect: "One real free slot is offered. Only a clear yes moves the visit.",
    early: true,
    steps: [answer, speak("Come sometime after lunch, maybe"), press("1", " to take it"), hangUp],
    check: moved,
  },
  {
    title: "Asks for a slot that is full",
    expect: "Told that it is full, and offered the nearest free one.",
    early: true,
    steps: [answer, press("3", " for another time"), speak("2 to 4 please"), press("1", " to take it"), hangUp],
    check: moved,
  },
  {
    title: "Reports a burning smell",
    expect: "Fixed safety words, and an urgent job for a person.",
    steps: [answer, speak("There is a burning smell from the machine")],
    check: (view) => view.tasks.some((t) => t.urgent),
  },
  {
    title: "Asks what the repair costs",
    expect: "Only the visit charge is told. A person explains the rest.",
    steps: [answer, speak("How much will the repair cost?"), press("1", " to confirm"), hangUp],
    check: (view) => view.result === "confirmed" && view.tasks.length > 0,
  },
  {
    title: "Wants no more calls",
    expect: "The call ends and the number is blocked. The visit is not cancelled.",
    steps: [answer, speak("Do not call me again")],
    check: (view) => view.do_not_call || flagged(view, "do_not_call"),
  },
];

const pause = (ms) => new Promise((done) => setTimeout(done, ms));

export function startTest(index, auto) {
  return attempt(async () => {
    const test = TESTS[index];
    const early = (v) => ["ac", "fridge"].includes(v.appliance) && v.slot?.window < 14;
    const free = state.board.closed ? [] : state.board.visits.filter((v) => notCalled(v) && v.slot?.day === "tomorrow");
    const visit = test.early ? free.find(early) : (free.find((v) => !early(v)) ?? free[0]);
    if (!visit) return notify("No customer is left for this test. Start the day again from the Demo menu.");
    closeCall();
    await openCall(caseIdOf(visit));
    await ring();
    update({ test: { index, step: 0, auto, caseId: state.call.id } });
    go(callLink(state.call.id));
    if (auto) await play(state.test);
  });
}

/** Take the steps one after another. Each waits for the server, then leaves a moment to read. */
export async function play(test) {
  test.auto = true;
  update();
  while (state.test === test && test.auto && test.step < TESTS[test.index].steps.length) {
    await pause(1100);
    if (state.test !== test || !test.auto) return;
    if (!(await takeStep())) test.auto = false;
  }
  update();
}

export async function takeStep() {
  const { test, call } = state;
  if (!test || call?.id !== test.caseId || call.busy) return false;
  const { type, value } = TESTS[test.index].steps[test.step];
  const before = test.step;
  if (type === "redial") await ring();
  else await send(type, value);
  return test.step > before;
}

export function pauseTest() {
  state.test.auto = false;
  update();
}
export const stopTest = () => update({ test: null });

/** Tick off the next step when exactly that was done, with any button. */
watchers.add((type, value) => {
  const { test, call } = state;
  if (!test || call.id !== test.caseId) return;
  const { steps, check } = TESTS[test.index];
  const next = steps[test.step];
  if (next?.type !== type || (next.value ?? "") !== value) return;
  test.step++;
  if (test.step === steps.length) {
    const { case_id, customer, reason } = call.view;
    state.results[test.index] = { ok: check(call.view), caseId: case_id, customer, reason };
  }
  update();
});
