// The eight cases, played against the real server.

import { callLink } from "../board.js";
import { TESTS, startTest } from "../play.js";
import { state } from "../store.js";
import { Status, Table, WorkButton } from "../ui.js";
import { html } from "../vendor/preact-htm.js";

export function Tests() {
  const rows = TESTS.map((test, index) => ({ ...test, index, result: state.results[index] }));
  const columns = [
    { label: "Case", class: "w-case", cell: (t) => html`<b>${t.index + 1}. ${t.title}</b><small>${t.steps.map((s) => s.label).join(", ")}</small>` },
    { label: "Expected", class: "w-half", cell: (t) => t.expect },
    { label: "Result now", class: "w-half", cell: (t) => html`<${Outcome} result=${t.result} />` },
    {
      label: "Run",
      class: "w-run",
      cell: (t) => html`<div class="row end">
        <${WorkButton} aria-label="Step by step: ${t.title}" onClick=${() => startTest(t.index, false)}>Step by step<//>
        <${WorkButton} aria-label="Play: ${t.title}" onClick=${() => startTest(t.index, true)}>Play<//>
      </div>`,
    },
  ];
  return html`<div class="page">
    <header class="page-head">
      <div>
        <h1 tabindex="-1">Test cases</h1>
        <p>Play makes a real call, step by step. Each case uses a new customer. A fresh day gives the published result.</p>
      </div>
    </header>
    <${Table} label="Test cases" columns=${columns} rows=${rows} id=${(t) => t.index} />
  </div>`;
}

const Outcome = ({ result }) =>
  result
    ? html`<${Status} is=${result.ok ? ["As expected", "good"] : ["Different", "bad"]} />
        <small><a href=${callLink(result.caseId)}>${result.customer}</a>: ${result.reason ?? "Waits for a person"}</small>`
    : html`<small>Not played</small>`;
