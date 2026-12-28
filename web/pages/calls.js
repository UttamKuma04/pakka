// Every call of the day in one table. The reason is what people come for, so it gets the room.

import { callLink, caseIdOf, openTasks, slotOfCase } from "../board.js";
import { state } from "../store.js";
import { Status, Table, Tabs } from "../ui.js";
import { html, useState } from "../vendor/preact-htm.js";
import { APPLIANCES, DAYS, HOURS, IN_WHATSAPP, callStatus, clock, flagText, lengthText, sameSlot } from "../words.js";

const GROUPS = [
  { id: "all", text: "All" },
  { id: "todo", text: "To call" },
  { id: "live", text: "Live" },
  { id: "settled", text: "Settled" },
  { id: "needs", text: "Needs you" },
];

/** A visit nobody has called has no case yet, only a visit. */
export const linkId = (call) => call.case_id ?? caseIdOf({ id: call.visit_id });

// Kept while the page is away, so coming back from a call shows the same list.
const kept = { group: "all", search: "" };

export function Calls() {
  const [group, setGroup] = useState(kept.group);
  const [search, setSearch] = useState(kept.search);
  Object.assign(kept, { group, search });
  if (!state.calls) return html`<div class="page"><h1 tabindex="-1">Calls</h1><p class="empty">Loading</p></div>`;

  const waiting = new Set(openTasks().map((t) => t.case_id));
  const groupOf = (call) => {
    if (waiting.has(call.case_id)) return "needs";
    if (call.status === "live") return "live";
    return ["ready", "retry"].includes(call.status) ? "todo" : "settled";
  };
  const words = search.trim().toLowerCase();
  const found = state.calls.filter((c) =>
    [c.customer, c.area, APPLIANCES[c.appliance], c.reason].join(" ").toLowerCase().includes(words),
  );
  const rows = found.filter((c) => group === "all" || groupOf(c) === group);
  const tabs = GROUPS.map((g) => ({ ...g, count: found.filter((c) => g.id === "all" || groupOf(c) === g.id).length }));

  return html`<div class="page">
    <header class="page-head"><h1 tabindex="-1">Calls</h1></header>
    <div class="tools">
      <${Tabs} label="Which calls" items=${tabs} value=${group} onChange=${setGroup} panel="calls" />
      <input
        type="search"
        aria-label="Search calls"
        placeholder="Search name, area or reason"
        value=${search}
        onInput=${(event) => setSearch(event.target.value)}
      />
    </div>
    <div id="calls" role="tabpanel">
      ${rows.length
        ? html`<${Table} label="Calls" columns=${columns(waiting)} rows=${rows} id=${linkId} rowClass=${() => "opens"} />`
        : html`<p class="empty">${words ? "No call matches this search." : "No calls here."}</p>`}
    </div>
  </div>`;
}

function marks({ channel, flags }) {
  const all = new Set([...(channel === "whatsapp" ? [IN_WHATSAPP] : []), ...flags.map((f) => flagText(f, channel))]);
  return [...all].map((mark, i) => (i ? mark[0].toLowerCase() + mark.slice(1) : mark)).join(", ");
}

const columns = (waiting) => [
  {
    label: "Customer",
    class: "w-name",
    cell: (c) => html`<a class="row-link" href=${callLink(linkId(c))}>${c.customer}</a>
      <small>${APPLIANCES[c.appliance]}, ${c.area}</small>`,
  },
  { label: "Time slot", class: "w-slot", cell: (c) => html`<${SlotNow} call=${c} />` },
  {
    label: "Outcome",
    class: "w-status",
    cell: (c) => html`<${Status} is=${callStatus({ ...c, needs: waiting.has(c.case_id), urgent: c.urgent && waiting.has(c.case_id) })} />`,
  },
  { label: "What happened", class: "w-fill", cell: (c) => html`<span class="clamp">${c.reason ?? (c.status === "retry" ? "No answer. One more call is made." : "")}</span>` },
  {
    label: "Marks",
    class: "w-marks",
    cell: (c) => html`<small class="clamp">${marks(c)}</small>`,
  },
  {
    label: "Called",
    class: "w-time",
    cell: (c) =>
      c.started_at &&
      html`${clock(c.started_at)}<small>${c.attempt > 1 ? `call ${c.attempt} of 2` : lengthText(c.seconds)}</small>`,
  },
];

function SlotNow({ call }) {
  const { slot_before: before, slot_now: now, purpose } = call;
  const short = (slot) => `${slot.day === "tomorrow" ? "" : `${DAYS[slot.day]}, `}${HOURS[slot.window]}`;
  // An offer has no slot of its own until the customer takes it.
  if (purpose === "offer") {
    const slot = now ?? slotOfCase(call.case_id); // the board can be a few seconds behind this list
    return slot && html`${short(slot)}<small>${call.result === "filled" ? "from waiting list" : "offered"}</small>`;
  }
  if (!now) return html`<del>${short(before)}</del><small>given up</small>`;
  return html`${short(now)}${before && !sameSlot(before, now) && html`<small>was ${short(before)}</small>`}`;
}
