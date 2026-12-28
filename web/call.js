// The one open call: what the customer does, what comes back, and the microphone. The server decides everything.

import { casePath, get, post, stream } from "./api.js";
import { caseIdOf } from "./board.js";
import { clearNotice, loadBoard, notify, state, update } from "./store.js";

/** Told about every action that reached the server, so a test case can follow along. */
export const watchers = new Set();

const isOpen = (call) => state.call === call;
/** A message is open until it is answered or a newer one takes its place. */
export const isWaiting = (m) => m.out && m.status === "sent" && (m.buttons.length > 0 || Boolean(m.wants));

/** Jev labels a call that is over once the customer said something, on the phone or in WhatsApp. */
export const isRead = (view) => Boolean(view?.ended && view.disposition) && (view.disposition.line === "answered" || view.channel === "whatsapp");

export async function openCall(id) {
  if (state.call?.id === id) return;
  closeCall();
  const visit = state.board.visits.find((v) => !v.case_id && caseIdOf(v) === id);
  const call = { id, view: null, pending: [], busy: false, ringing: false, room: null, seen: { whatsapp: 0, sms: 0 }, error: null };
  call.visit = visit ?? null; // set while nobody has called this visit, so the server has no case yet
  update({ call });
  if (!visit) await refreshCall();
  if (isOpen(call) && call.view) {
    // Old messages count as read. Only what still waits for an answer is new.
    for (const channel of ["whatsapp", "sms"]) {
      const waiting = call.view.phone.threads[channel].filter(isWaiting).length;
      call.seen[channel] = incoming(call.view, channel) - waiting;
    }
    update();
  }
}

export function closeCall() {
  state.call?.room?.disconnect();
  if (state.call) update({ call: null });
}

export const incoming = (view, channel) => view.phone.threads[channel].filter((m) => m.out).length;
export const unseen = (call, channel) => (call.view ? incoming(call.view, channel) - call.seen[channel] : 0);
export function markSeen(channel) {
  const { call } = state;
  if (!call?.view || !unseen(call, channel)) return;
  call.seen[channel] = incoming(call.view, channel);
  update();
}

function show(call, view) {
  Object.assign(call, { view, visit: null, pending: [], error: null });
  update();
}

/** Read the call again. The answer is dropped if something was sent in the meantime. */
export async function refreshCall() {
  const { call } = state;
  if (!call || call.busy) return;
  // A visit nobody had called may have been called from somewhere else since.
  if (call.visit && !state.board.visits.some((v) => v.id === call.visit.id && v.case_id)) return;
  const before = call.view;
  try {
    const view = await get(casePath(call.id));
    if (isOpen(call) && !call.busy && call.view === before && JSON.stringify(view) !== JSON.stringify(before)) show(call, view);
  } catch (error) {
    if (isOpen(call) && !call.view && !call.visit) update({ call: Object.assign(call, { error: error.message }) });
  }
}

/** Make the phone ring. The first time, this also creates the call on the server. */
export async function ring() {
  const { call } = state;
  if (!call || call.busy) return;
  if (call.visit) {
    const { case_id } = await post("/api/calls", { visit_id: call.visit.id });
    const view = await get(casePath(case_id));
    if (!isOpen(call)) return;
    Object.assign(call, { id: case_id, visit: null, view });
  }
  call.ringing = true;
  watchers.forEach((tell) => tell("redial", ""));
  update();
}

/** One action at a time. A retry sends the same event again with the same id, so it can never count twice. */
async function act(call, line, work, retry) {
  if (!call?.view || call.busy) return false;
  const wasRinging = call.ringing;
  Object.assign(call, { busy: true, ringing: false, pending: line ? [line] : [] });
  clearNotice();
  update();
  try {
    const view = await work(call);
    if (!isOpen(call)) return false;
    call.busy = false;
    show(call, view);
    return true;
  } catch (error) {
    if (!isOpen(call)) return false;
    Object.assign(call, { busy: false, ringing: wasRinging, pending: [] });
    notify(error.message, retry && { label: "Try again", run: retry });
    return false;
  } finally {
    loadBoard();
  }
}

const said = (who, by, text, channel = "call") => ({ kind: "line", who, by, text, channel });

/** Something that happens on the phone line: start, key, speech, no_answer or hangup. */
export async function send(type, value = "", event_id = crypto.randomUUID()) {
  const { call } = state;
  const line = { key: said("customer", "key", value), speech: said("customer", "speech", value) }[type];
  const work = async () => {
    let view = null;
    for await (const reply of stream(casePath(call.id, "events"), { event_id, type, value })) {
      if (!isOpen(call)) return null;
      if (reply.error) throw new Error(reply.error);
      if (reply.done) view = reply.done.view;
      if (reply.say) {
        call.pending.push(said("pakka", reply.say.by, reply.say.text));
        update();
      }
    }
    if (!view) throw new Error("The reply stopped halfway.");
    return view;
  };
  const done = await act(call, line, work, () => send(type, value, event_id));
  if (done) watchers.forEach((tell) => tell(type, value));
  return done;
}

/** Something the customer does on WhatsApp: tap, text or location. */
export async function message(type, value, message_id, event_id = crypto.randomUUID()) {
  const { call } = state;
  const line = type === "tap" ? null : said("customer", type, value, "whatsapp");
  const body = { event_id, type, value, message_id };
  const work = async () => (await post(casePath(call.id, "messages"), body)).view;
  return act(call, line, work, () => message(type, value, message_id, event_id));
}

export function takeOver() {
  const { call } = state;
  return act(call, null, async () => (await post(casePath(call.id, "takeover"))).view);
}

/** Pakka's voice, a person's words. */
export function sayAsPerson(text, event_id = crypto.randomUUID()) {
  const { call } = state;
  const work = async () => (await post(casePath(call.id, "say"), { event_id, text })).view;
  return act(call, said("person", "person", text), work, () => sayAsPerson(text, event_id));
}

/** A decision or a correction made elsewhere on the page can bring back a newer view of this call. */
export function takeView(view) {
  if (view && state.call?.id === view.case_id) show(state.call, view);
}

export function pressKey(key) {
  const { call } = state;
  if (!call?.view || call.busy || call.ringing || call.view.ended) return;
  if (!call.room) return send("key", key);
  const code = { "*": 10, "#": 11 }[key] ?? Number(key);
  call.room.localParticipant
    .publishDtmf(code, key)
    .catch(() => notify("That key did not reach the call. Press it again."));
}

export const hangUp = () => (state.call.room ? state.call.room.disconnect() : send("hangup"));

/* ---------- microphone ---------- */

/** In a voice call the voice agent sends the events. The page only listens and draws. */
export async function talk() {
  const { call } = state;
  await import("./vendor/livekit-client.umd.js").catch(() => {
    throw new Error("The microphone tool did not load. You can still type.");
  });
  const { Room, RoomEvent, createLocalAudioTrack } = globalThis.LivekitClient;
  // The microphone comes first: joining the room starts the call, and a blocked microphone must not start one.
  const microphone = await createLocalAudioTrack().catch(() => {
    throw new Error("The microphone is blocked. Allow it in the browser, or type instead.");
  });
  const room = new Room();
  const sounds = [];
  room.on(RoomEvent.TrackSubscribed, (track) => track.kind === "audio" && sounds.push(track.attach()));
  let earlier = Promise.resolve(); // lines are drawn in the order they were said
  room.registerTextStreamHandler("pakka", (reader) => {
    const text = reader.readAll();
    earlier = earlier
      .then(async () => {
        const heard = JSON.parse(await text);
        if (isOpen(call)) hearAgent(call, heard);
      })
      .catch((error) => console.warn("a line from the call was lost", error));
  });
  room.on(RoomEvent.Disconnected, () => {
    sounds.forEach((sound) => sound.remove());
    microphone.stop();
    call.room = null;
    if (isOpen(call)) {
      update();
      setTimeout(() => readToTheEnd(call), 1200);
    }
  });
  try {
    const { url, token } = await post(casePath(call.id, "voice"));
    if (!isOpen(call)) throw new Error("left the call");
    await room.connect(url, token);
    await room.localParticipant.publishTrack(microphone);
  } catch (error) {
    microphone.stop();
    room.disconnect();
    if (!isOpen(call)) return;
    throw new Error(error.status ? error.message : "The voice call did not connect. You can still type.");
  }
  if (!isOpen(call)) return room.disconnect();
  Object.assign(call, { room, ringing: false });
  update();
}

function hearAgent(call, { heard, say, view, ended }) {
  if (heard) call.pending.push(said("customer", "speech", heard));
  if (say) call.pending.push(said("pakka", say.by, say.text));
  if (view) show(call, view);
  // The agent closes the room after its last words. This is only a backstop.
  if (ended) setTimeout(() => call.room?.disconnect(), 15000);
  update();
}

/** After a voice call the agent hangs up and the call is reviewed once more, which takes a few seconds. */
async function readToTheEnd(call) {
  for (let tries = 0; tries < 20 && isOpen(call) && !call.room; tries++) {
    await refreshCall();
    if (call.view.ended) break;
    await new Promise((wait) => setTimeout(wait, 1000));
  }
  loadBoard();
}
