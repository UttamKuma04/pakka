// What the page knows. Everything on screen is drawn from here, and only `update` changes it.

import { get } from "./api.js";

export const state = {
  route: [],
  board: null,
  calls: null,
  readers: null,
  call: null, // the open call, see call.js
  test: null, // the test case being played, see play.js
  results: {}, // what each test case gave
  notice: null, // { text, action }
  question: null, // { title, text, yes, answer }
  offline: false,
};

let draw = () => {};
export const onChange = (fn) => void (draw = fn);
export function update(patch = {}) {
  Object.assign(state, patch);
  draw();
}

export const notify = (text, action = null) => update({ notice: { text, action } });
export const clearNotice = () => state.notice && update({ notice: null });

/** Ask before something that cannot be taken back. */
export const ask = (title, text, yes) =>
  new Promise((done) => {
    const answer = (ok) => {
      update({ question: null });
      done(ok);
    };
    update({ question: { title, text, yes, answer } });
  });

let boardText = "";
let newest = 0;
/** The board is replaced only when something on it is different. */
export async function loadBoard() {
  const mine = ++newest;
  try {
    const board = await get("/api/board");
    if (mine !== newest) return;
    const text = JSON.stringify(board);
    if (text === boardText && !state.offline) return;
    boardText = text;
    update({ board, offline: false });
  } catch (error) {
    if (mine === newest && !state.offline) update({ offline: error.message });
  }
}

export async function loadCalls() {
  try {
    update(await get("/api/calls"));
  } catch (error) {
    if (!error.offline) notify(error.message); // the offline line is already shown by the board
  }
}

/** Run a button's work and show a failure in plain words. */
export async function attempt(work) {
  clearNotice();
  try {
    return await work();
  } catch (error) {
    notify(error.message);
  } finally {
    loadBoard();
  }
}

export const go = (hash) => (location.hash = hash);
