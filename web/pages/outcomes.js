// How the day went, counted from real calls. A person can correct a label, and it is marked.

import { callLink, openTasks } from "../board.js";
import { state } from "../store.js";
import { Pick, Status, Table } from "../ui.js";
import { html, useState } from "../vendor/preact-htm.js";
import { MOOD, WHY, callStatus, changed, flagText, knownMood, resultWord } from "../words.js";
import { correct } from "./call.js";
import { linkId } from "./calls.js";

const count = (rows, keys) => {
  const totals = new Map();
  for (const row of rows) for (const key of [keys(row)].flat()) if (key) totals.set(key, (totals.get(key) ?? 0) + 1);
  return [...totals].sort((a, b) => b[1] - a[1]);
};

export function Outcomes() {
  const [only, setOnly] = useState(null); // { title, key }
  if (!state.calls) return html`<div class="page"><h1 tabindex="-1">Outcomes</h1><p class="empty">Loading</p></div>`;
  const waiting = new Set(openTasks().map((t) => t.case_id));
  const visits = state.calls.filter((c) => c.purpose === "reminder");
  const over = state.calls.filter((c) => ["finished", "paused"].includes(c.status) && !c.with_person);
  const ended = (c) => (c.status === "finished" && c.result ? resultWord(c.result)[0] : c.status === "ready" ? "Not called" : callStatus(c)[0]);
  const gaveUp = over.filter((c) => changed(c.result));
  const why = (c) => (c.why ? WHY[c.why] : "Being read");
  const needs = (c) => openTasks().filter((t) => t.case_id === c.case_id).map((t) => flagText(t.kind, c.channel));

  const groups = [
    { title: "Where visits stand", from: visits, of: ended, none: "" },
    { title: "Why customers changed", from: gaveUp, of: why, none: "Nobody changed a visit." },
    { title: "What needs a person", from: state.calls.filter((c) => waiting.has(c.case_id)), of: needs, none: "Nothing needs a person." },
  ];
  const chosen = groups.find((g) => g.title === only?.title);
  const rows = chosen ? chosen.from.filter((c) => [chosen.of(c)].flat().includes(only.key)) : over;

  return html`<div class="page">
    <header class="page-head">
      <div>
        <h1 tabindex="-1">Outcomes</h1>
        <p>${over.length ? `${over.length} of ${state.calls.length} calls are over.` : "No call is over yet."}</p>
      </div>
    </header>
    <div class="thirds">
      ${groups.map((g) => html`<${Counts} key=${g.title} ...${g} only=${only} setOnly=${setOnly} />`)}
    </div>
    ${over.length > 0 &&
    html`<section>
      <div class="section-head">
        <h2>${only ? `${only.title}: ${only.key.toLowerCase()}` : "Calls that are over"}</h2>
        ${only && html`<button type="button" class="link" onClick=${() => setOnly(null)}>Show all</button>`}
      </div>
      <${Table} label="Calls and their labels" columns=${columns(waiting)} rows=${rows} id=${linkId} />
    </section>`}
  </div>`;
}

function Counts({ title, from, of, none, only, setOnly }) {
  const lines = count(from, of);
  const chosen = (key) => only?.title === title && only.key === key;
  return html`<section>
    <h2>${title}</h2>
    ${lines.length === 0 && html`<p class="empty">${none}</p>`}
    <ul class="counts">
      ${lines.map(
        ([key, n]) => html`<li key=${key}>
          <button type="button" aria-pressed=${String(chosen(key))} onClick=${() => setOnly(chosen(key) ? null : { title, key })}>
            <span>${key}</span><b>${n}</b><small>of ${from.length}</small>
          </button>
        </li>`,
      )}
    </ul>
  </section>`;
}

const columns = (waiting) => {
  const label = (c, field, options) => {
    if (field === "why" && !changed(c.result)) return null;
    if (c[field] == null) return (c.answered || c.channel === "whatsapp") && html`<small>Being read</small>`;
    return html`<${Pick} label="${field === "why" ? "Why" : "Mood"} for ${c.customer}" value=${field === "mood" ? knownMood(c.mood, c.corrected) : c[field]} options=${options} onChange=${correct(c.case_id, field)} />
      ${c.corrected.includes(field) && html`<small>Corrected</small>`}`;
  };
  return [
    { label: "Customer", class: "w-name", cell: (c) => html`<a href=${callLink(linkId(c))}>${c.customer}</a>` },
    { label: "Outcome", class: "w-status", cell: (c) => html`<${Status} is=${callStatus({ ...c, needs: waiting.has(c.case_id), urgent: c.urgent && waiting.has(c.case_id) })} />` },
    { label: "What happened", class: "w-fill", cell: (c) => html`<span class="clamp">${c.reason}</span>` },
    { label: "Why", class: "w-pick", cell: (c) => label(c, "why", WHY) },
    { label: "Mood", class: "w-pick", cell: (c) => label(c, "mood", MOOD) },
  ];
};
