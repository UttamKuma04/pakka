// One call: what was said on the left, what it means next to it, and the customer's phone.

import { callLink, callOrder, slotOfCase } from "../board.js";
import { isRead, ring, sayAsPerson, takeOver, takeView } from "../call.js";
import { casePath, post } from "../api.js";
import { Decide } from "../decide.js";
import { TESTS, pauseTest, play, startTest, stopTest, takeStep } from "../play.js";
import { attempt, loadCalls, state } from "../store.js";
import { Button, Pick, Quote, Status, WorkButton } from "../ui.js";
import { html, useEffect, useLayoutEffect, useRef, useState } from "../vendor/preact-htm.js";
import { APPLIANCES, IN_WHATSAPP, LANGS, MOOD, READERS, WHY, callStatus, changed, clock, decisionText, firstName, knownMood, langOf, sameSlot, slotText, speed } from "../words.js";
import { Phone } from "./phone.js";

export function Call({ id }) {
  const { call } = state;
  const [phone, setPhone] = useState(true);
  const [lit, setLit] = useState(null); // the turn whose line is highlighted
  const title = useRef();
  const ready = call?.id === id && (call.view || call.visit);
  useEffect(() => ready && title.current?.focus(), [Boolean(ready)]);

  if (!ready)
    return html`<div class="page">
      <p><a href="#/calls">Calls</a></p>
      <h1 tabindex="-1">${call?.error ? "This call cannot be shown" : "Loading"}</h1>
      ${call?.error && html`<p>${call.error}</p>`}
    </div>`;

  const { view, visit } = call;
  return html`<div class="call">
    <${Head} call=${call} title=${title} phone=${phone} setPhone=${setPhone} />
    ${state.test?.caseId === id && html`<${TestBar} call=${call} />`}
    <div class="call-body ${phone ? "" : "no-phone"}">
      <${Transcript} call=${call} lit=${lit} />
      <aside class="result" aria-label="Result">
        ${view ? html`<${Result} view=${view} onTurn=${setLit} />` : html`<p class="empty">${firstName(visit.customer)} has not been called yet.</p>`}
      </aside>
      ${phone && html`<${Phone} call=${call} onHide=${() => setPhone(false)} />`}
    </div>
  </div>`;
}

/* ---------- who, when, and what can be done ---------- */

function Head({ call, title, phone, setPhone }) {
  const { view, visit, ringing } = call;
  const who = view ?? { ...visit, purpose: "reminder", status: "ready", slot_before: visit.slot, slot_now: visit.slot };
  const order = callOrder();
  const at = order.indexOf(call.id);
  const task = view?.tasks.find((t) => t.status === "open");
  const status = ringing ? ["Ringing", "live"] : callStatus({ ...who, urgent: task?.urgent, needs: task });
  const inWhatsApp = view?.status === "live" && view.channel === "whatsapp" && !view.with_person;
  const canRing = !state.board.closed && !ringing && (!view || ["ready", "retry"].includes(view.status) || inWhatsApp) && !who.do_not_call;
  const again = view && view.status !== "ready";
  const live = view?.status === "live" && !view.with_person && !ringing && !inWhatsApp;
  const step = (to, text) =>
    order[to] ? html`<a class="button" href=${callLink(order[to])}>${text}</a>` : html`<${Button} disabled>${text}<//>`;
  return html`<header class="call-head">
    <div class="call-who">
      <p class="crumb"><a href="#/calls">Calls</a></p>
      <h1 tabindex="-1" ref=${title}>${who.customer} <${Status} is=${status} /></h1>
      <p>
        ${[APPLIANCES[who.appliance], who.area, LANGS[who.lang]].filter(Boolean).join(", ")}
        <span class="slots"><${Slots} who=${who} /></span>
        ${who.do_not_call && html`<${Status} is=${["Do not phone", "bad"]} />`}
      </p>
    </div>
    <div class="row">
      ${step(at - 1, "Previous")} ${step(at + 1, "Next")}
      ${!phone && html`<${Button} onClick=${() => setPhone(true)}>Show phone<//>`}
      ${live && html`<${WorkButton} onClick=${takeOver} disabled=${call.busy || call.room}>Take over<//>`}
      ${canRing &&
      html`<${WorkButton} kind=${inWhatsApp ? "" : "primary"} disabled=${call.busy} onClick=${() => attempt(ring)}>
        ${again ? "Call again" : `Call ${firstName(who.customer)}`}
      <//>`}
    </div>
  </header>`;
}

function Slots({ who }) {
  const { slot_before: before, slot_now: now, purpose } = who;
  const withTech = (slot) => `${slotText(slot)}${slot.technician ? ` with ${slot.technician}` : ""}`;
  if (purpose === "offer") {
    const slot = now ?? slotOfCase(who.case_id);
    return slot && html`${who.result === "filled" ? "Now has" : "Offered"} ${withTech(slot).replace(/^./, (first) => first.toLowerCase())}`;
  }
  if (!now) return html`<del>${slotText(before)}</del> No slot now`;
  if (before && !sameSlot(before, now)) return html`<del>${slotText(before)}</del> ${withTech(now)}`;
  return withTech(now);
}

function TestBar({ call }) {
  const { test } = state;
  const { title, steps, expect } = TESTS[test.index];
  const over = test.step >= steps.length;
  const result = state.results[test.index];
  const more = test.index + 1 < TESTS.length;
  return html`<section class="test-bar" aria-label="Test case">
    <p>
      <b>Test ${test.index + 1}. ${title}</b>
      ${over
        ? html` ${result?.ok ? "Gave the expected result." : "Did not give the expected result."}`
        : html` Step ${test.step + 1} of ${steps.length}: ${steps[test.step].label}`}
      <small>${expect}</small>
    </p>
    <div class="row">
      ${!over && test.auto && html`<${Button} onClick=${pauseTest}>Pause<//>`}
      ${!over && !test.auto && html`<${Button} kind="primary" disabled=${call.busy} onClick=${takeStep}>Do this step<//>`}
      ${!over && !test.auto && html`<${Button} onClick=${() => play(test)}>Play the rest<//>`}
      ${over && more && html`<${WorkButton} onClick=${() => startTest(test.index + 1, true)}>Play test ${test.index + 2}<//>`}
      <a class="button" href="#/tests" onClick=${over ? stopTest : undefined}>All tests</a>
    </div>
  </section>`;
}

/* ---------- what was said ---------- */

const WHO = (name) => ({ pakka: "Pakka", customer: firstName(name), person: "Our team" });

/** Saved as "[pressed 1: Confirm]", "[tapped: Cancel]" or "[shared location: ...]". A key is only "1" until it is saved. */
function lineText({ by, text }) {
  const [, act, what] = text.match(/^\[(tapped|shared location): (.*)\]$/) ?? [];
  if (act === "tapped" && by === "tap") return html`Tapped <kbd>${what}</kbd>`;
  if (act && by === "location") return `Shared location: ${what}`;
  if (by !== "key") return text;
  const [, key, label] = text.match(/^\[?(?:pressed )?([0-9*#])(?:: (.*?))?\]?$/) ?? [];
  return key ? html`Pressed <kbd>${key}</kbd>${label && ` ${label}`}` : text;
}

function Transcript({ call, lit }) {
  const { view, visit, pending, busy, ringing, room } = call;
  const box = useRef();
  const items = [...(view?.timeline ?? []), ...pending];
  const names = WHO((view ?? visit).customer);
  const lengthBefore = useRef(null);
  useLayoutEffect(() => {
    // A finished call opens at its first words. A running one follows the newest line.
    if (lengthBefore.current !== null || !view?.ended) box.current.scrollTop = box.current.scrollHeight;
    lengthBefore.current = items.length;
  }, [items.length, ringing]);
  useEffect(() => {
    if (lit) box.current.querySelector(".lit")?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [lit]);

  let speaker = null;
  let shown = null; // a time is written once, not on every line
  let count = { line: 0, step: 0 };
  const row = (item) => {
    if (item.kind === "step") {
      speaker = null;
      return html`<p key="s${count.step++}" class="step">${item.text}</p>`;
    }
    if (item.kind === "message" && item.who !== "customer") {
      speaker = null;
      return html`<p key="m${item.id}" class="step">
        ${item.channel === "sms" ? "SMS" : "WhatsApp"} sent: <span lang=${langOf(item.text)}>${item.text}</span>
      </p>`;
    }
    const mark = item.channel === "whatsapp" ? "WhatsApp" : null;
    const time = item.at ? clock(item.at) : shown;
    const same = speaker === item.who + mark && time === shown;
    speaker = item.who + mark;
    const newTime = time !== shown;
    shown = time;
    const isLit = lit && item.who === "customer" && item.turn != null && item.turn === lit.turn;
    return html`<div key="l${count.line++}" class="said ${item.who} ${isLit ? "lit" : ""} ${pending.includes(item) ? "new" : ""}">
      <span class="who ${same ? "hidden" : ""}">${names[item.who]}${mark && html`<small>${mark}</small>`}${newTime && html`<small><time datetime=${item.at}>${time}</time></small>`}</span>
      <p lang=${langOf(item.text)}>${lineText(item)}</p>
    </div>`;
  };

  const name = firstName((view ?? visit).customer);
  const live = view && !view.ended && !ringing && view.status === "live";
  const turn = busy
    ? "Pakka is replying"
    : ringing
      ? `${name}'s phone is ringing. Answer it on the phone.`
      : view?.with_person
        ? "You have the call. Pakka says only what you type."
        : room
          ? "The microphone is on."
          : live
            ? `Waiting for ${name}${view.channel === "whatsapp" ? " on WhatsApp" : ""}`
            : "";
  return html`<section class="talk" aria-label="Conversation">
    <div class="lines-said" role="log" aria-live="polite" tabindex="0" aria-label="What was said" ref=${box}>
      ${items.length ? items.map(row) : html`<p class="empty">${ringing ? "" : "No words yet."}</p>`}
    </div>
    <p class="turn" role="status">${turn}</p>
    ${view?.with_person && html`<${Composer} busy=${busy} />`}
  </section>`;
}

function Composer({ busy }) {
  const [text, setText] = useState("");
  const submit = async (event) => {
    event.preventDefault();
    if (text.trim() && (await sayAsPerson(text.trim()))) setText("");
  };
  return html`<form class="composer" onSubmit=${submit}>
    <label class="field">
      <span>Pakka will say this</span>
      <input maxlength="300" autocomplete="off" value=${text} onInput=${(event) => setText(event.target.value)} />
    </label>
    <button class="button primary" disabled=${busy || !text.trim()}>Say it</button>
  </form>`;
}

/* ---------- what it means ---------- */

const TOPICS = { visit: "Visit", time: "Time", problem: "Problem", landmark: "Landmark", offer: "Offer", danger: "Safety", contact: "Calls" };

function Result({ view, onTurn }) {
  const open = view.tasks.filter((t) => t.status === "open");
  const settled = view.tasks.filter((t) => t.status === "done");
  const topics = [...new Set(view.statements.map((s) => s.topic))];
  const facts = [
    ["Problem", !topics.includes("problem") && view.details.problem],
    ["Landmark", !topics.includes("landmark") && view.details.landmark],
  ].filter(([, text]) => text);
  return html`
    ${open.map(
      (task) => html`<section key=${task.id}>
        <h2>${task.blocking ? "You decide" : "To do"} ${task.urgent && html`<${Status} is=${["Urgent", "bad"]} />`}</h2>
        <p>${task.reason}</p>
        ${task.notes.map((note) => html`<p class="quiet">${note.text ?? note}</p>`)}
        <${Decide} task=${task} />
      </section>`,
    )}
    ${(view.reason || view.status === "retry") &&
    !open.some((t) => t.blocking) &&
    html`<section>
      <h2>${view.ended || view.status === "retry" ? "Result" : "So far"}</h2>
      <p>${view.status === "retry" ? "No answer. The slot is kept and one more call is made." : view.reason}</p>
      ${view.disposition?.line === "no_answer" && view.channel === "whatsapp" && html`<p class="quiet">${IN_WHATSAPP}</p>`}
      ${settled.map((t) => t.resolution && html`<p class="quiet">${decisionText(t.resolution)}</p>`)}
    </section>`}
    ${(topics.length > 0 || facts.length > 0) &&
    html`<section>
      <h2>What ${firstName(view.customer)} said</h2>
      <dl class="facts">
        ${topics.map(
          (topic) => html`<div key=${topic}>
            <dt>${TOPICS[topic] ?? topic}</dt>
            ${view.statements
              .filter((s) => s.topic === topic)
              .map((s) => html`<dd key=${s.id}><${Statement} is=${s} onTurn=${onTurn} /></dd>`)}
          </div>`,
        )}
        ${facts.map(([name, text]) => html`<div key=${name}><dt>${name}</dt><dd lang=${langOf(text)}>${text}</dd></div>`)}
      </dl>
    </section>`}
    ${isRead(view) && html`<${Labels} view=${view} />`}
    ${view.next.length > 0 &&
    html`<section>
      <h2>What happened next</h2>
      <ol class="next">
        ${view.next.map(
          (n) => html`<li key=${n.at + n.text}>
            <time datetime=${n.at}>${clock(n.at)}</time>
            ${n.case_id && n.case_id !== view.case_id ? html`<a href=${callLink(n.case_id)}>${n.text}</a>` : html`<span>${n.text}</span>`}
          </li>`,
        )}
      </ol>
    </section>`}
    ${view.readings.length > 0 && html`<${Readings} view=${view} />`}
  `;
}

const Statement = ({ is: { text, quote, status, turn }, onTurn }) => html`<button
  type="button"
  class="fact"
  title="Show where this was said"
  onClick=${() => onTurn({ turn })}
>
  ${status === "replaced" ? html`<del>${text}</del>` : html`<b>${text}</b>`}
  ${quote && html`<${Quote}>${quote}<//>`}
</button>`;

export const correct = (caseId, field) => (value) =>
  attempt(async () => {
    takeView((await post(casePath(caseId, "disposition"), { field, value })).view);
    if (state.calls) await loadCalls(); // the counts on Outcomes
  });

function Labels({ view }) {
  const { why, mood, unsure, repeated, wants_person, corrected } = view.disposition;
  if (!mood) return html`<section><h2>Labels</h2><p class="quiet">Reading the call</p></section>`;
  const heard = [
    unsure >= 0.5 && "sounded unsure",
    repeated >= 0.5 && "had to repeat",
    wants_person >= 0.5 && "wants to talk to a person",
  ].filter(Boolean);
  const label = (name, field, value, options) => html`<div>
    <dt>${name}</dt>
    <dd>
      <${Pick} label=${name} value=${value} options=${options} onChange=${correct(view.case_id, field)} />
      ${corrected.includes(field) && html`<small>Corrected by a person</small>`}
    </dd>
  </div>`;
  return html`<section>
    <h2>Labels</h2>
    <dl class="pairs">
      ${changed(view.result) && label("Why", "why", why, WHY)}
      ${label("Mood", "mood", knownMood(mood, corrected), MOOD)}
      ${heard.length > 0 && html`<div><dt>Heard</dt><dd>${firstName(view.customer)} ${heard.join(", ")}</dd></div>`}
    </dl>
  </section>`;
}

const READ = {
  visit_intent: "visit",
  answer: "answer",
  commitment: "how firm",
  time: "time",
  problem: "problem",
  landmark: "landmark",
  question: "question",
  danger: "danger",
  do_not_call: "no more calls",
};

const readText = (value) => (value === true ? "yes" : String(value.value ?? value.quote ?? value).replaceAll("_", " "));

function Readings({ view }) {
  const words = (turn) => view.timeline.find((t) => t.kind === "line" && t.turn === turn && t.who === "customer");
  const read = (r) =>
    Object.entries(r.read ?? {})
      .filter(([, value]) => value != null && value !== false && value !== "none" && value !== "")
      .map(([key, value]) => `${READ[key] ?? key}: ${readText(value)}`)
      .join(", ");
  return html`<details>
    <summary>How this was decided</summary>
    <p class="quiet">Models only read the words. Fixed rules decide.</p>
    <ol class="readings">
      ${view.readings.map((r) => {
        const line = words(r.turn);
        return html`<li key=${r.turn}>
          ${line && html`<p lang=${langOf(line.text)}>${lineText(line)}</p>`}
          <small>
            ${[READERS[r.by] ?? r.by, r.by !== "rule" && r.ms != null && speed(r.ms), r.sure != null && `${r.sure.toFixed(2)} sure`].filter(Boolean).join(", ")}
          </small>
          ${read(r) && html`<small>${read(r)}</small>`}
        </li>`;
      })}
    </ol>
  </details>`;
}
