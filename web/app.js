// The frame around every page: where we are, the sidebar, and one shared look at the server every three seconds.

import { openTasks } from "./board.js";
import { closeCall, isRead, openCall, refreshCall } from "./call.js";
import { post } from "./api.js";
import { ask, attempt, clearNotice, go, loadBoard, loadCalls, notify, onChange, state, update } from "./store.js";
import { Button, Menu, Question } from "./ui.js";
import { html, render, useEffect, useLayoutEffect, useRef, useState } from "./vendor/preact-htm.js";
import { people } from "./words.js";
import { Call } from "./pages/call.js";
import { Calls } from "./pages/calls.js";
import { How } from "./pages/how.js";
import { NeedsYou } from "./pages/needs.js";
import { Outcomes } from "./pages/outcomes.js";
import { Tests } from "./pages/tests.js";
import { Tomorrow } from "./pages/tomorrow.js";

const PAGES = {
  "": { name: "Tomorrow", page: Tomorrow },
  calls: { name: "Calls", page: Calls },
  "needs-you": { name: "Needs you", page: NeedsYou },
  outcomes: { name: "Outcomes", page: Outcomes },
  tests: { name: "Test cases", page: Tests },
  how: { name: "How it decides", page: How },
};

function Sidebar() {
  const [open, setOpen] = useState(false);
  const [here] = state.route;
  useEffect(() => setOpen(false), [here]);
  const waiting = state.board ? openTasks().length : 0;
  const link = (path) => html`<a
    class="nav-link"
    href="#/${path}"
    aria-current=${(here ?? "") === path ? "page" : undefined}
    onClick=${() => setOpen(false)}
  >
    ${PAGES[path].name}
    ${path === "needs-you" && waiting > 0 && html`<span class="count" aria-label="${waiting} waiting">${waiting}</span>`}
  </a>`;
  const demo = [
    { text: "Let the others answer", aside: "Simulated", disabled: !state.board || state.board.closed, run: letOthersAnswer },
    { text: "Start the day again", disabled: !state.board, run: startAgain },
  ];
  return html`<header class="side ${open ? "open" : ""}">
    <a class="brand" href="#/">Pakka</a>
    <button type="button" class="button side-toggle" aria-expanded=${String(open)} onClick=${() => setOpen(!open)}>
      ${open ? "Close" : "Menu"}
    </button>
    <nav aria-label="Pages">
      ${link("")} ${link("calls")} ${link("needs-you")} ${link("outcomes")}
      <hr />
      ${link("tests")} ${link("how")}
    </nav>
    <div class="side-foot">
      <${Menu} label="Demo" items=${demo} />
      <p>Sahaj Home Repair</p>
    </div>
  </header>`;
}

const letOthersAnswer = () =>
  attempt(async () => {
    const { played } = await post("/api/day/play");
    notify(played ? `Simulated: ${people(played, "customer")} answered and pressed 1.` : "Nobody is left to answer.");
  });

async function startAgain() {
  const sure = await ask("Start the day again?", "Every call and decision made today is erased, and the sample day comes back.", "Start again");
  if (!sure) return;
  await attempt(async () => {
    await post("/api/day/reset");
    closeCall();
    update({ test: null, results: {}, calls: null });
    go("#/");
  });
}

function Notice() {
  const { offline, notice } = state;
  const text = offline || notice?.text;
  const act = () => {
    const { run } = notice.action;
    clearNotice();
    run();
  };
  return html`<div role="alert">
    ${text &&
    html`<div class=${offline ? "notice" : "notice floats"}>
      <p>${text}${offline && " Trying again every few seconds."}</p>
      ${!offline && notice.action && html`<${Button} onClick=${act}>${notice.action.label}<//>`}
      ${!offline && html`<${Button} kind="quiet" onClick=${clearNotice}>Close<//>`}
    </div>`}
  </div>`;
}

function App() {
  const [, redraw] = useState(0);
  // Preact queues this, so a change made while the page is being drawn waits for the next drawing.
  useLayoutEffect(() => onChange(() => redraw((n) => n + 1)), []);
  const [path = "", id] = state.route;
  const place = path === "needs-you" ? path : state.route.join("/");
  const before = useRef(place);
  useEffect(() => {
    if (before.current !== place) document.querySelector("h1")?.focus();
    before.current = place;
  }, [place]);
  const entry = PAGES[path] ?? PAGES[""];
  const Page = path === "calls" && id ? Call : entry.page;
  return html`<a class="skip" href="#main" onClick=${toMain}>Skip to the page</a>
    <${Sidebar} />
    <main id="main" class=${Page === Call || Page === NeedsYou ? "fixed" : ""} tabindex="-1">
      <${Notice} />
      ${state.board
        ? html`<${Page} key=${Page === Call ? id : path} id=${id} />`
        : html`<div class="page"><p class="empty">${state.offline ? "The day is shown as soon as the server answers." : "Loading"}</p></div>`}
    </main>
    ${state.question && html`<${Question} ...${state.question} />`}`;
}

function toMain(event) {
  event.preventDefault();
  document.getElementById("main").focus();
}

/* ---------- where we are ---------- */

const wantsCalls = () => state.route[0] === "outcomes" || (state.route[0] === "calls" && !state.route[1]);

function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  update({ route: parts });
  const caseId = parts[0] === "calls" ? parts[1] : null;
  if (state.board) {
    if (caseId) openCall(caseId);
    else closeCall();
  }
  if (wantsCalls()) loadCalls();
  document.title = `${(PAGES[parts[0] ?? ""] ?? PAGES[""]).name} · Pakka`;
}

/* ---------- one look every three seconds ---------- */

let beat = 0;
let seen = null; // the board at the last look. An action reloads the board too, and that counts as a change
let looking = false;
async function look() {
  if (document.visibilityState !== "visible" || looking) return;
  looking = true;
  beat++;
  await loadBoard();
  const changed = state.board !== seen;
  seen = state.board;
  // Labels are read shortly after a call ends, which the board does not show, so look again now and then.
  if (wantsCalls() && (changed || beat % 5 === 0)) await loadCalls();
  const view = state.call?.view;
  const unread = isRead(view) && !view.disposition.mood;
  if (state.call && (changed || (view && !view.ended) || unread) && !state.offline) await refreshCall();
  looking = false;
}

addEventListener("hashchange", route);
document.addEventListener("visibilitychange", look);
setInterval(look, 3000);
route();
render(html`<${App} />`, document.body);
await loadBoard();
route();
