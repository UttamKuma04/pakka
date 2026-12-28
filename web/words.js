// The words and formats every page shares.

export const HOURS = { 10: "10 to 12", 12: "12 to 2", 14: "2 to 4", 16: "4 to 6" };
export const DAYS = { tomorrow: "Tomorrow", day_after: "Day after" };
export const APPLIANCES = { ac: "AC", fridge: "Fridge", washing_machine: "Washing machine", microwave: "Microwave" };
export const LANGS = { en: "English", hi: "Hindi", hinglish: "Hinglish" };

/** word, tone. Colour never stands alone: the word is always shown. */
const RESULTS = {
  confirmed: ["Confirmed", "good"],
  moved: ["Moved", "good"],
  filled: ["From waiting list", "good"],
  cancelled: ["Cancelled", "plain"],
  declined: ["Not taken", "plain"],
  no_answer: ["No answer", "plain"],
  day_closed: ["Day closed", "plain"],
  slot_gone: ["Slot was taken", "plain"],
  do_not_call: ["No more calls", "plain"],
  with_human: ["Needs you", "warn"],
  unconfirmed: ["Not confirmed", "warn"],
  still_waiting: ["Still waiting", "plain"],
  booked: ["Not called", "quiet"],
};
export const resultWord = (result) => RESULTS[result] ?? ["Finished", "plain"];

/** One status for a call, whether it comes from the list or from the call itself. */
export function callStatus({ status, result, urgent, with_person, needs, channel, flags = [] }) {
  if (urgent) return ["Urgent", "bad"];
  if (with_person || (status === "live" && flags.includes("takeover"))) return ["With a person", "warn"];
  if (status === "live") return [channel === "whatsapp" ? "On WhatsApp" : "Live now", "live"];
  if (status === "retry") return ["No answer yet", "warn"];
  if (status === "paused") return ["Needs you", "warn"];
  if (status === "finished") return result === "with_human" && !needs ? ["Finished", "plain"] : resultWord(result);
  return ["Not called", "quiet"];
}

const FLAGS = {
  danger: "Danger",
  do_not_call: "No more calls",
  price: "Asked the price",
  question: "Asked a question",
  details: "Details missing",
  unclear: "Not clear",
  wrong_key: "Wrong key",
  time: "Asked for another time",
  slot_gone: "Slot was taken",
  late: "Late change",
  no_answer: "No answer",
  takeover: "Taken over",
  unsure: "Sounded unsure",
  wants_person: "Wants a person",
};
export const IN_WHATSAPP = "Answered in WhatsApp";
/** Nobody picked up the phone, but a customer who then wrote in WhatsApp did answer. */
export const flagText = (flag, channel) => (flag === "no_answer" && channel === "whatsapp" ? IN_WHATSAPP : (FLAGS[flag] ?? "Something else"));

export const WHY = {
  not_home: "Will not be home",
  already_fixed: "Already fixed",
  too_costly: "Too costly",
  went_elsewhere: "Went elsewhere",
  other: "Another reason",
  not_said: "Did not say",
  not_clear: "Not clear",
};
export const MOOD = { fine: "Fine", worried: "Worried", annoyed: "Annoyed", not_clear: "Not clear" };
/** Keys alone tell nothing about a mood, so "not clear" stays blank unless a person chose it. */
export const knownMood = (mood, corrected) => (mood === "not_clear" && !corrected.includes("mood") ? null : mood);
export const READERS = { rule: "Key or fixed rule", jev: "Jev", haiku: "Haiku", none: "Nobody" };

export const slotText = (slot) => (slot ? `${DAYS[slot.day]}, ${HOURS[slot.window]}` : "No slot");
export const sameSlot = (a, b) => a?.day === b?.day && a?.window === b?.window && a?.technician === b?.technician;
export const firstName = (name) => name.split(" ")[0];
const quoted = (text) => `“${text}”`;
export const people = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export const clock = (at) =>
  at ? new Date(at).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", hour12: true }).toLowerCase() : "";
export const dateText = (day, style) => new Date(`${day}T12:00`).toLocaleDateString("en-IN", style);
export const lengthText = (seconds) =>
  !seconds ? "" : seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
export const speed = (ms) => (ms == null ? "" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

/** A reason is only worth asking for when the customer gave something up. */
export const changed = (result) => ["cancelled", "moved", "declined"].includes(result);

/** Screen readers and fonts need to know which lines are Hindi. */
export const langOf = (text) => (/[\u0900-\u097F]/.test(text ?? "") ? "hi" : undefined);

const ACTIONS = { keep: "Kept the slot", move: "Moved the visit", free: "Freed the slot", done: "Done" };
/** What a person decided. The server saves the action and their note as one line: "keep: will ring them" or "done will ring them". */
export function decisionText(resolution) {
  const [, action, note] = (resolution ?? "").match(/^(keep|move|free|done):?\s*(.*)$/s) ?? [];
  return action ? [ACTIONS[action], note].filter(Boolean).join(": ") : (resolution ?? "");
}
