// The day at a glance: what waits for a person, the schedule, who is next in line, what just happened.

import { callLink, caseIdOf, nextCall, notCalled, openTasks } from "../board.js";
import { openCall, ring } from "../call.js";
import { post } from "../api.js";
import { ask, attempt, go, state } from "../store.js";
import { Quote, Status, Table, Tabs, WorkButton } from "../ui.js";
import { html, useState } from "../vendor/preact-htm.js";
import { APPLIANCES, HOURS, clock, dateText, firstName, people, resultWord, slotText } from "../words.js";

export function Tomorrow() {
  const { board } = state;
  const next = board.closed ? null : nextCall();
  return html`<div class="page">
    <header class="page-head">
      <div>
        <h1 tabindex="-1">Tomorrow <small>${dateText(board.day, { weekday: "long", day: "numeric", month: "long" })}</small></h1>
        <p>${sentence(board)}</p>
      </div>
      ${!board.closed &&
      html`<div class="row">
        <${WorkButton} kind=${next ? "" : "primary"} onClick=${closeDay}>Close the day<//>
        ${next &&
        html`<${WorkButton} kind="primary" onClick=${() => startCall(next)}>
          ${board.summary.not_called === board.summary.total ? "Start calls" : `Call ${firstName(next.name)} next`}
        <//>`}
      </div>`}
    </header>
    ${board.report && html`<${Report} report=${board.report} />`}
    <${Waiting4You} />
    <${Schedule} />
    <div class="pair">
      <${WaitingList} />
      <${Latest} />
    </div>
  </div>`;
}

function sentence({ closed, summary, report, visits }) {
  if (closed && !report) return "The day is closed. The results are being counted.";
  if (closed) return `The day is closed. All ${report.total} customers have a result and a reason.`;
  const { total, settled, needs_you, refilled, not_called } = summary;
  if (not_called === total) return `${total} visits are booked. Nobody has been called yet.`;
  const going = visits.filter((v) => ["live", "retry"].includes(v.case_status)).length;
  const parts = [
    `${settled} of ${total} visits are settled`,
    going > 0 && `${going} ${going === 1 ? "is" : "are"} being called`,
    not_called && `${not_called} not called yet`,
  ];
  const needs = needs_you ? ` ${people(needs_you, "thing needs", "things need")} you.` : "";
  const refill = refilled ? ` ${people(refilled, "freed slot", "freed slots")} filled.` : "";
  return `${parts.filter(Boolean).join(", ")}.${needs}${refill}`;
}

const startCall = ({ caseId }) =>
  attempt(async () => {
    await openCall(caseId);
    await ring();
    go(callLink(caseId));
  });

async function closeDay() {
  const left = state.board.visits.filter(notCalled).length;
  const text = `${left ? `${people(left, "customer has", "customers have")} not been called. ` : ""}No new call starts after this. Anything unfinished goes to a person.`;
  if (await ask("Close the day?", text, "Close the day")) await attempt(() => post("/api/day/close"));
}

function Waiting4You() {
  const tasks = openTasks();
  if (!tasks.length) return null;
  return html`<section aria-labelledby="needs">
    <h2 id="needs">Needs you</h2>
    <ul class="lines">
      ${tasks.slice(0, 4).map(
        (t) => html`<li key=${t.id}>
          <a class="line-link" href="#/needs-you/${t.id}">
            <b>${t.customer}</b>
            <span class="fill">${t.urgent && html`<${Status} is=${["Urgent", "bad"]} />${" "}`}${t.reason}</span>
          </a>
        </li>`,
      )}
    </ul>
    ${tasks.length > 4 && html`<p><a href="#/needs-you">All ${tasks.length}</a></p>`}
  </section>`;
}

/* ---------- the schedule ---------- */

function Schedule() {
  const [day, setDay] = useState("tomorrow");
  const { board } = state;
  const days = board.days.map(({ label, day: date }) => ({
    id: label,
    text: dateText(date, { weekday: "short", day: "numeric", month: "short" }),
  }));
  return html`<section aria-labelledby="schedule">
    <div class="section-head">
      <h2 id="schedule">Schedule</h2>
      <${Tabs} look="switch" label="Day" items=${days} value=${day} onChange=${setDay} panel="grid" />
    </div>
    <table class="grid" id="grid">
      <thead>
        <tr>
          <th scope="col"><span class="hidden">Technician</span></th>
          ${board.windows.map((w) => html`<th scope="col">${HOURS[w]}</th>`)}
        </tr>
      </thead>
      <tbody>
        ${board.technicians.map(
          (tech) => html`<tr key=${tech.id}>
            <th scope="row">
              <b>${tech.name}</b>
              <small>${tech.skills.map((s) => APPLIANCES[s]).join(", ")}</small>
            </th>
            ${tech.cells[day].map((cell) => html`<td key=${cell.window} data-time=${HOURS[cell.window]}><${Cell} cell=${cell} id="${tech.id}-${day}-${cell.window}" /></td>`)}
          </tr>`,
        )}
      </tbody>
    </table>
  </section>`;
}

/** A word only when something changed. A visit nobody has called yet stays quiet. */
function cellStatus(cell, visit) {
  const caseId = cell.case_id ?? visit?.case_id; // a slot from the waiting list has no visit in this list
  const tasks = openTasks().filter((t) => t.case_id === caseId);
  if (tasks.some((t) => t.urgent)) return ["Urgent", "bad"];
  if (tasks.some((t) => t.kind === "takeover")) return ["With a person", "warn"];
  if (cell.state === "held") return ["Being offered", "warn"];
  if (cell.state === "accepted") return ["Said yes, call not over", "warn"];
  if (visit?.case_status === "live") return ["Being called", "live"];
  if (visit?.case_status === "retry") return ["No answer yet", "warn"];
  if (visit?.case_status === "paused") return ["Needs you", "warn"];
  return cell.visit_status === "booked" ? null : resultWord(cell.visit_status);
}

function Cell({ cell, id }) {
  if (cell.state === "off") return html`<div class="cell off">Not working</div>`;
  const visit = state.board.visits.find((v) => v.id === cell.visit_id);
  const caseId = cell.case_id ?? (visit ? caseIdOf(visit) : null);
  const status = cell.state === "open" ? null : cellStatus(cell, visit);
  const why = cell.reason && html`<span class="tip" role="tooltip" id=${id}>${cell.reason}${cell.quote && html` <${Quote}>${cell.quote}<//>`}</span>`;
  const inside = cell.state === "open"
    ? html`<span>Open</span>${why}`
    : html`<b>${cell.customer}</b><small>${APPLIANCES[cell.appliance]}</small>${status && html`<${Status} is=${status} />`}${why}`;
  const look = cell.state === "open" ? "cell open" : "cell";
  if (caseId) return html`<a class=${look} href=${callLink(caseId)} aria-describedby=${why ? id : undefined}>${inside}</a>`;
  return html`<div class=${look} tabindex=${why ? 0 : undefined} aria-describedby=${why ? id : undefined}>${inside}</div>`;
}

/* ---------- the waiting list and the latest ---------- */

function WaitingList() {
  const { waiting, offers } = state.board;
  const line = waiting.filter((w) => w.status === "waiting");
  const times = (w) => (w.windows.length === 4 ? "Any time" : w.windows.map((x) => HOURS[x]).join(", "));
  const ASKED = { asking: "Being asked about", accepted: "Said yes to", declined: "Did not take", no_answer: "Did not answer about", slot_gone: "Was too late for", do_not_call: "Was not called about", day_closed: "The day closed before an answer about" };
  return html`<section aria-labelledby="waiting">
    <h2 id="waiting">Waiting list</h2>
    ${line.length
      ? html`<ol class="lines numbered">
            ${line.map((w) => {
              const offer = offers.find((o) => o.waiting_id === w.id);
              return html`<li key=${w.id}>
                <b>${w.customer}</b>
                <span class="fill">
                  ${APPLIANCES[w.appliance]}. ${times(w)}
                  ${offer && html`<br /><a href=${callLink(offer.case_id)}>${ASKED[offer.result] ?? "Asked about"} ${slotText(offer.slot).toLowerCase()}</a>`}
                </span>
                <small>since ${dateText(w.waiting_since.slice(0, 10), { day: "numeric", month: "short" })}</small>
              </li>`;
            })}
          </ol>
          <p class="note">A freed slot goes to whoever has the fewest other times, then to whoever has waited longest.</p>`
      : html`<p class="empty">Nobody is waiting.</p>`}
  </section>`;
}

function Latest() {
  const { latest } = state.board;
  return html`<section aria-labelledby="latest">
    <h2 id="latest">Latest</h2>
    ${latest.length
      ? html`<ol class="lines">
          ${latest.slice(0, 6).map(
            (l) => html`<li key=${l.at + l.text}>
              <time datetime=${l.at}>${clock(l.at)}</time>
              ${l.case_id ? html`<a class="fill plain" href=${callLink(l.case_id)}>${l.text}</a>` : html`<span class="fill">${l.text}</span>`}
            </li>`,
          )}
        </ol>`
      : html`<p class="empty">Nothing has happened yet.</p>`}
  </section>`;
}

/* ---------- the closed day ---------- */

function Report({ report }) {
  const parts = [
    ["confirmed", "confirmed"],
    ["moved", "moved"],
    ["cancelled", "cancelled"],
    ["filled", "from the waiting list"],
    ["still_waiting", "still waiting"],
    ["with_human", "with a person"],
  ];
  const columns = [
    { label: "Customer", class: "w-name", cell: (r) => html`<b>${r.customer}</b>` },
    { label: "Result", class: "w-status", cell: (r) => html`<${Status} is=${r.result === "with_human" ? ["With a person", "warn"] : resultWord(r.result)} />` },
    { label: "Why", class: "w-fill", cell: (r) => r.reason },
  ];
  return html`<section aria-labelledby="report">
    <h2 id="report" class="hidden">The day in numbers</h2>
    <p class="sum">
      ${parts.map(([key, word], i) => html`${i > 0 && html`<i>+</i>`}<span><b>${report[key]}</b> ${word}</span>`)}
      <i>=</i><span><b>${report.total}</b> customers</span>
    </p>
    <${Table} label="Each customer and the reason" columns=${columns} rows=${report.rows} id=${(r) => r.id} />
  </section>`;
}
