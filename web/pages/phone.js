// The customer's side, played by whoever is at the screen: the call, WhatsApp and SMS.

import { hangUp, incoming, isWaiting, markSeen, message, pressKey, send, talk, unseen } from "../call.js";
import { attempt, state } from "../store.js";
import { Button, Tabs, WorkButton } from "../ui.js";
import { html, useEffect, useLayoutEffect, useRef, useState } from "../vendor/preact-htm.js";
import { clock, firstName, langOf } from "../words.js";

const KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"];

export function Phone({ call, onHide }) {
  const [tab, setTab] = useState("call");
  const box = useRef();
  const inside = useRef(false);
  const { view } = call;
  const fresh = (channel) => unseen(call, channel) || null;

  useEffect(() => {
    if (tab !== "call") markSeen(tab);
  }, [tab, view && tab !== "call" && incoming(view, tab)]);

  useLayoutEffect(() => {
    if (call.ringing) setTab("call");
  }, [call.ringing]);

  // When the button that was just pressed goes away, the focus stays on the phone.
  useLayoutEffect(() => {
    if (inside.current && document.activeElement === document.body) box.current.focus({ preventScroll: true });
  });

  const keys = (event) => {
    if (tab !== "call" || event.target.matches("input") || event.metaKey || event.ctrlKey || event.altKey) return;
    if (KEYS.includes(event.key)) pressKey(event.key);
  };
  return html`<section
    class="phone"
    aria-label="Customer's phone, simulated"
    tabindex="-1"
    ref=${box}
    onKeyDown=${keys}
    onfocusin=${() => (inside.current = true)}
    onfocusout=${(event) => event.relatedTarget && !box.current.contains(event.relatedTarget) && (inside.current = false)}
  >
    <header>
      <h2>Customer's phone <small>(simulated)</small></h2>
      <${Button} kind="quiet" onClick=${onHide}>Hide<//>
    </header>
    <${Tabs}
      label="Phone"
      items=${[
        { id: "call", text: "Call" },
        { id: "whatsapp", text: "WhatsApp", count: fresh("whatsapp") },
        { id: "sms", text: "SMS", count: fresh("sms") },
      ]}
      value=${tab}
      onChange=${setTab}
      panel="phone-panel"
    />
    <div class="phone-panel" id="phone-panel" role="tabpanel">
      ${tab === "call" && html`<${Line} call=${call} toWhatsApp=${() => setTab("whatsapp")} />`}
      ${tab === "whatsapp" && html`<${Thread} key="whatsapp" call=${call} channel="whatsapp" />`}
      ${tab === "sms" && html`<${Thread} key="sms" call=${call} channel="sms" />`}
    </div>
  </section>`;
}

/* ---------- the phone line ---------- */

function Line({ call, toWhatsApp }) {
  const { view, visit, ringing, busy, room } = call;
  const name = firstName((view ?? visit).customer);

  if (ringing)
    return html`<div class="ringing">
      <p><b>Sahaj Home Repair</b> is calling ${name}</p>
      <${Button} kind="primary" onClick=${() => send("start")}>Answer and type<//>
      ${state.board.voice && html`<${WorkButton} onClick=${() => attempt(talk)}>Answer with microphone<//>`}
      <${Button} onClick=${() => send("no_answer")}>Do not answer<//>
    </div>`;

  if (!view || view.ended || view.status === "ready" || view.channel === "whatsapp") return html`<p class="empty">${idle(view, name)}</p>`;

  const asks = view.phone.threads.whatsapp.some((m) => m.wants && isWaiting(m));
  return html`<div class="line">
    ${asks &&
    html`<p class="hint">Pakka asked for the location on WhatsApp. <button type="button" class="link" onClick=${toWhatsApp}>Open WhatsApp</button></p>`}
    <div class="keypad" role="group" aria-label="Keypad">
      ${KEYS.map((key) => {
        const label = !view.with_person && view.menu.find((m) => m.key === key)?.label; // a person hears keys, they decide nothing
        return html`<button type="button" key=${key} class=${label ? "asked" : ""} aria-disabled=${String(busy)} onClick=${() => pressKey(key)}>
          ${key}${label && html`<small>${label}</small>`}
        </button>`;
      })}
    </div>
    ${room
      ? html`<p class="hint">The microphone is on. Speak, or use the keys.</p>`
      : html`<${Speak} key=${call.id} busy=${busy} label="Say something as ${name}" send=${(text) => send("speech", text)} button="Say" />`}
    <${Button} disabled=${busy} onClick=${hangUp}>Hang up<//>
  </div>`;
}

function idle(view, name) {
  if (!view || view.status === "ready") return `Not ringing. Press Call ${name} above.`;
  if (view.status === "retry") return `${name} did not answer. Press Call again above, or reply on WhatsApp.`;
  if (view.status === "live") return `${name} is answering on WhatsApp now.`;
  if (view.do_not_call) return "The call is over. Pakka will not call or write again.";
  return `The call is over.${view.phone.threads.whatsapp.length ? ` ${name} can still write on WhatsApp.` : ""}`;
}

function Speak({ busy, label, button, send }) {
  const [text, setText] = useState("");
  const submit = (event) => {
    event.preventDefault();
    const words = text.trim();
    if (!words || busy) return;
    setText("");
    send(words);
  };
  return html`<form class="speak" onSubmit=${submit}>
    <input
      maxlength="600"
      autocomplete="off"
      aria-label=${label}
      placeholder=${label}
      value=${text}
      onInput=${(event) => setText(event.target.value)}
    />
    <button class="button" disabled=${busy}>${button}</button>
  </form>`;
}

/* ---------- messages ---------- */

function Thread({ call, channel }) {
  const { view, visit, busy } = call;
  const messages = view?.phone.threads[channel] ?? [];
  const name = firstName((view ?? visit).customer);
  const box = useRef();
  useLayoutEffect(() => {
    box.current.scrollTop = box.current.scrollHeight;
  }, [messages.length]);
  const canWrite = channel === "whatsapp" && messages.length > 0 && !view.do_not_call;
  return html`<div class="thread">
    <div class="messages" ref=${box} tabindex="0" role="log" aria-label="Messages">
      ${messages.length === 0 && html`<p class="empty">No messages yet.</p>`}
      ${messages.map(
        (m) => html`<div key=${m.id} class="message ${m.out ? "" : "own"}">
          <p lang=${langOf(m.text)}>${m.text}</p>
          <small>${clock(m.at)}${m.out && channel === "sms" ? ", SMS" : ""}</small>
          ${m.buttons.length > 0 &&
          html`<div class="taps">
            ${m.buttons.map(
              (b) => html`<${Button}
                disabled=${busy || !isWaiting(m)}
                aria-pressed=${m.answered ? String(m.answered === b.value) : undefined}
                onClick=${() => message("tap", b.value, m.id)}
              >
                ${b.label}
              <//>`,
            )}
          </div>`}
          ${m.wants === "location" &&
          html`<div class="taps">
            <${Button} disabled=${busy || !isWaiting(m)} onClick=${() => message("location", view.phone.home, m.id)}>
              ${m.answered ? "Location shared" : "Share location"}
            <//>
          </div>`}
        </div>`,
      )}
    </div>
    ${canWrite && html`<${Speak} busy=${busy} label="Write as ${name}" send=${(text) => message("text", text)} button="Send" />`}
  </div>`;
}
