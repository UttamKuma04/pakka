// Calls that stopped for a person. Pick one on the left, decide on the right.

import { callLink, openTasks } from "../board.js";
import { Decide } from "../decide.js";
import { state } from "../store.js";
import { Quote, Status, Tabs } from "../ui.js";
import { html, useState } from "../vendor/preact-htm.js";
import { APPLIANCES, clock, decisionText } from "../words.js";

export function NeedsYou({ id }) {
  const open = openTasks();
  const done = state.board.tasks.filter((t) => t.status === "done").reverse();
  const asked = state.board.tasks.find((t) => String(t.id) === id);
  const [tab, setTab] = useState(asked?.status === "done" ? "done" : "open");
  const list = tab === "open" ? open : done;
  const task = list.find((t) => t === asked) ?? list[0];
  const tabs = [
    { id: "open", text: "Open", count: open.length },
    { id: "done", text: "Done", count: done.length },
  ];
  return html`<div class="inbox ${asked ? "picked" : ""}">
    <div class="inbox-list">
      <h1 tabindex="-1">Needs you</h1>
      <${Tabs} label="Which" items=${tabs} value=${tab} onChange=${setTab} panel="tasks" />
      <ul id="tasks">
        ${list.map(
          (t) => html`<li key=${t.id}>
            <a href="#/needs-you/${t.id}" aria-current=${t === task ? "true" : undefined}>
              <span><b>${t.customer}</b>${t.urgent && t.status === "open" ? html`<${Status} is=${["Urgent", "bad"]} />` : html`<time>${clock(t.created_at)}</time>`}</span>
              <small class="clamp">${t.status === "done" ? decisionText(t.resolution) : t.reason}</small>
            </a>
          </li>`,
        )}
      </ul>
      ${list.length === 0 && html`<p class="empty">${tab === "open" ? "Nothing waits for you." : "Nothing decided yet."}</p>`}
    </div>
    <div class="inbox-item">${task && html`<${Task} key=${task.id} task=${task} />`}</div>
  </div>`;
}

function Task({ task }) {
  const visit = state.board.visits.find((v) => v.case_id === task.case_id);
  const facts = [
    visit && APPLIANCES[visit.appliance],
    visit?.area,
    task.purpose === "offer" && "from the waiting list",
    `stopped at ${clock(task.created_at)}`,
  ];
  return html`<article>
    <p class="back"><a href="#/needs-you">All</a></p>
    <h2>${task.customer} ${task.urgent && html`<${Status} is=${["Urgent", "bad"]} />`}</h2>
    <p class="quiet">${facts.filter(Boolean).join(", ")}. <a href=${callLink(task.case_id)}>Open the call</a></p>
    <p class="reason">${task.reason}</p>
    ${task.quote && html`<blockquote><${Quote}>${task.quote}<//></blockquote>`}
    ${task.notes.map((note) => html`<p>Added later: ${note.text ?? note}</p>`)}
    ${task.do_not_phone && html`<p><${Status} is=${["Do not phone this customer", "bad"]} /> They asked for no more calls.</p>`}
    ${task.status === "open"
      ? html`<${Decide} task=${task} />`
      : html`<p class="decided"><b>Decided by a person.</b> ${decisionText(task.resolution)}</p>`}
  </article>`;
}
