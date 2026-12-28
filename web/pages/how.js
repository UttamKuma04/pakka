// What decides, who reads, what may be said, and the data behind it.

import { get } from "../api.js";
import { Table, Tabs, WorkButton } from "../ui.js";
import { html, useEffect, useState } from "../vendor/preact-htm.js";
import { people, speed } from "../words.js";

const READER_ROWS = [
  { id: "rule", name: "Fixed rule", does: 'Danger words and "do not call me". No model is asked.' },
  { id: "jev", name: "Jev", does: "Reads plain turns, and labels the call when it is over." },
  { id: "haiku", name: "Haiku", does: "Reads a turn when Jev is not sure or the exact words are needed." },
];

export function How() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const load = async () => {
    try {
      setData(await get("/api/data"));
      setError(null);
    } catch (problem) {
      setError(problem.message);
    }
  };
  useEffect(() => void load(), []);
  return html`<div class="page">
    <header class="page-head"><h1 tabindex="-1">How it decides</h1></header>
    ${data ? html`<${Body} data=${data} load=${load} />` : html`<p class="empty">${error ?? "Loading"}</p>`}
  </div>`;
}

function Body({ data, load }) {
  const readers = [
    { label: "Reader", class: "w-name", cell: (r) => html`<b>${r.name}</b>` },
    { label: "What it does", class: "w-fill", cell: (r) => r.does },
    { label: "Today", class: "w-num", cell: (r) => people(data.readers[r.id].turns, "turn") },
    { label: "Median time", class: "w-num", cell: (r) => speed(data.readers[r.id].ms) || "None yet" },
  ];
  const faq = [
    { label: "Question", class: "w-case", cell: (f) => f.question.split("?")[0] + "?" },
    { label: "What Pakka says", class: "w-fill", cell: (f) => f.answer_en },
    { label: "Then", class: "w-status", cell: (f) => (f.needs_human ? "A person follows up" : "") },
  ];
  return html`
    <section aria-labelledby="rules">
      <h2 id="rules">Rules</h2>
      <ol class="rules">
        ${data.rules.map((r) => html`<li key=${r.title}><b>${r.title}</b><p>${r.text}</p></li>`)}
      </ol>
    </section>
    <section aria-labelledby="readers">
      <h2 id="readers">Who reads the customer's words</h2>
      <${Table} label="Readers" columns=${readers} rows=${READER_ROWS} id=${(r) => r.id} />
    </section>
    <${Data} data=${data} load=${load} />
    <section aria-labelledby="faq">
      <h2 id="faq">Answers Pakka may give</h2>
      <${Table} label="Stored answers" columns=${faq} rows=${data.faq} id=${(f) => f.id} />
    </section>
  `;
}

function Data({ data, load }) {
  const [tab, setTab] = useState("schedule");
  const code = (text) => html`<pre tabindex="0">${text}</pre>`;
  const away = html`<p class="empty">MongoDB cannot be reached now. Calls still work, and are saved there when it is back.</p>`;
  const views = {
    schedule: () => html`${code(data.schedule_sql)}<${Rows} label="Schedule" rows=${data.schedule_rows} />`,
    human: () => html`${code(data.human_query)}${data.mongo_down ? away : html`<${Rows} label="Calls sent to a person" rows=${data.human_cases} />`}`,
    call: () =>
      data.sample_document
        ? code(JSON.stringify(data.sample_document, null, 2))
        : data.mongo_down
          ? away
          : html`<p class="empty">No call is saved yet. Finish one call first.</p>`,
    schema: () => code(data.schema_sql),
  };
  const tabs = [
    { id: "schedule", text: "Schedule, PostgreSQL" },
    { id: "human", text: "Calls for a person, MongoDB" },
    { id: "call", text: "One saved call" },
    { id: "schema", text: "Tables" },
  ];
  return html`<section aria-labelledby="data">
    <div class="section-head">
      <h2 id="data">The data behind it</h2>
      <${WorkButton} onClick=${load}>Run again<//>
    </div>
    <${Tabs} label="Data" items=${tabs} value=${tab} onChange=${setTab} panel="data-panel" />
    <div id="data-panel" role="tabpanel">${views[tab]()}</div>
  </section>`;
}

/** Rows exactly as the database returned them. */
function Rows({ label, rows }) {
  if (!rows.length) return html`<p class="empty">No rows yet.</p>`;
  const text = (value) => (value == null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value));
  const columns = Object.keys(rows[0]).map((name) => ({ label: name.replaceAll("_", " "), cell: (row) => text(row[name]) }));
  return html`<div class="wide" tabindex="0" role="region" aria-label=${label}>
    <${Table} label=${label} columns=${columns} rows=${rows} id=${(row) => rows.indexOf(row)} />
  </div>`;
}
