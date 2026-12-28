// The few controls every page is made of.

import { html, useEffect, useRef, useState } from "./vendor/preact-htm.js";
import { langOf } from "./words.js";

export const Status = ({ is: [word, tone] }) => html`<span class="status ${tone}">${word}</span>`;

export const Button = ({ kind = "", children, ...rest }) =>
  html`<button type="button" ...${rest} class="button ${kind}">${children}</button>`;

/** A button that does its work once, and cannot be pressed again while it runs. */
export function WorkButton({ onClick, disabled, children, ...rest }) {
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => () => (alive.current = false), []);
  const run = async () => {
    setBusy(true);
    await onClick();
    if (alive.current) setBusy(false);
  };
  return html`<${Button} ...${rest} disabled=${disabled || busy} onClick=${run}>${children}<//>`;
}

/** The customer's own words. A key or a button is shown without quote marks. */
export const Quote = ({ children }) =>
  html`<q class=${/^(pressed|tapped|shared) /.test(children) ? "key" : ""} lang=${langOf(children)}>${children}</q>`;

/** One choice out of a few. `tabs` is drawn as an underlined row, `switch` as a small joined control. */
export function Tabs({ items, value, onChange, label, look = "tabs", panel }) {
  const box = useRef();
  const move = (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = (items.findIndex((i) => i.id === value) + step + items.length) % items.length;
    onChange(items[next].id);
    box.current.children[next].focus();
  };
  return html`<div class=${look} role="tablist" aria-label=${label} ref=${box} onKeyDown=${move}>
    ${items.map(
      ({ id, text, count, aside }) => html`<button
        key=${id}
        type="button"
        role="tab"
        aria-selected=${String(id === value)}
        aria-controls=${panel}
        tabindex=${id === value ? 0 : -1}
        onClick=${() => onChange(id)}
      >
        ${text}${count != null && html` <span class="count">${count}</span>`}${aside && html` <span class="count">${aside}</span>`}
      </button>`,
    )}
  </div>`;
}

/** columns: [{ label, class, cell(row) }]. The first cell holds the link that opens the row. */
export const Table = ({ label, columns, rows, id, rowClass = () => "" }) => html`<table class="table" aria-label=${label}>
  <thead>
    <tr>
      ${columns.map((c) => html`<th scope="col" class=${c.class}>${c.label}</th>`)}
    </tr>
  </thead>
  <tbody>
    ${rows.map(
      (row) => html`<tr key=${id(row)} class=${rowClass(row)}>
        ${columns.map((c) => html`<td class=${c.class} data-label=${c.label}>${c.cell(row)}</td>`)}
      </tr>`,
    )}
  </tbody>
</table>`;

export function Menu({ label, items }) {
  const [open, setOpen] = useState(false);
  const box = useRef();
  useEffect(() => {
    if (!open) return;
    box.current.querySelector("[role=menuitem]:not(:disabled)")?.focus();
    const outside = (event) => !box.current.contains(event.target) && setOpen(false);
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  const keys = (event) => {
    if (!open) return;
    const choices = [...box.current.querySelectorAll("[role=menuitem]:not(:disabled)")];
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step) {
      event.preventDefault();
      choices[(choices.indexOf(document.activeElement) + step + choices.length) % choices.length].focus();
    }
    if (event.key === "Tab") setOpen(false);
    if (event.key === "Escape") {
      setOpen(false);
      box.current.querySelector("button").focus();
    }
  };
  return html`<div class="menu" ref=${box} onKeyDown=${keys}>
    <button type="button" class="nav-link" aria-haspopup="menu" aria-expanded=${String(open)} onClick=${() => setOpen(!open)}>
      ${label}
    </button>
    ${open &&
    html`<div role="menu" aria-label=${label}>
      ${items.map(
        (item) => html`<button
          type="button"
          role="menuitem"
          tabindex="-1"
          disabled=${item.disabled}
          onClick=${() => {
            setOpen(false);
            item.run();
          }}
        >
          ${item.text}${item.aside && html`<small>${item.aside}</small>`}
        </button>`,
      )}
    </div>`}
  </div>`;
}

export function Question({ title, text, yes, answer }) {
  const box = useRef();
  useEffect(() => box.current.showModal(), []);
  return html`<dialog ref=${box} aria-labelledby="question" onClose=${() => answer(box.current.returnValue === "yes")}>
    <form method="dialog">
      <h2 id="question">${title}</h2>
      <p>${text}</p>
      <div class="row end">
        <button class="button" value="no">Go back</button>
        <button class="button primary" value="yes">${yes}</button>
      </div>
    </form>
  </dialog>`;
}

/** A dash stands for a value nobody knows. It can still be set. */
export const Pick = ({ label, value, options, onChange }) => html`<select
  class="pick ${value == null ? "quiet" : ""}"
  aria-label=${label}
  value=${value ?? ""}
  onChange=${(event) => onChange(event.target.value)}
>
  ${value == null && html`<option value="" disabled>–</option>`}
  ${Object.entries(options).map(([key, text]) => html`<option value=${key} selected=${key === value}>${text}</option>`)}
</select>`;
