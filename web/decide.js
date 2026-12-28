// Where a person decides about a stopped call: keep the slot, move it, or give it up.

import { applianceOfCase, freeSlots, slotOfCase } from "./board.js";
import { takeView } from "./call.js";
import { post } from "./api.js";
import { attempt, state } from "./store.js";
import { Button, WorkButton } from "./ui.js";
import { html, useEffect, useState } from "./vendor/preact-htm.js";
import { DAYS, HOURS, firstName, sameSlot, slotText } from "./words.js";

const withWhom = (slot) => `${slotText(slot)}${slot?.technician ? ` with ${slot.technician}` : ""}`;

export function Decide({ task }) {
  const [mode, setMode] = useState(null);
  const [picked, setPicked] = useState(null);
  const [note, setNote] = useState("");
  useEffect(() => {
    setMode(null);
    setPicked(null);
    setNote("");
  }, [task.id]);

  const name = firstName(task.customer);
  const slot = slotOfCase(task.case_id);
  const isOffer = task.purpose === "offer";
  const kept = !isOffer || task.held || task.accepted; // an offer without a yes has gone to the next person
  const ranOut = !kept && task.kind === "takeover"; // nobody else is asked until a person frees it
  const resolve = (action, to) => () =>
    attempt(async () => {
      const { view } = await post(`/api/tasks/${task.id}/resolve`, { action, note, day: to?.day, window: to?.window });
      takeView(view);
    });

  const noteField = html`<label class="field">
    <span>Note <small>(optional)</small></span>
    <input maxlength="300" value=${note} autocomplete="off" onInput=${(event) => setNote(event.target.value)} />
  </label>`;

  if (!task.blocking)
    return html`<div class="decide">
      ${noteField}
      <div class="row"><${WorkButton} kind="primary" onClick=${resolve("done")}>Mark as done<//></div>
    </div>`;

  if (mode === "move") {
    // The time they already said yes to comes first, then the one Pakka was offering them.
    const theirs = [
      task.accepted && { ...task.accepted, why: `${name} said yes to this` },
      task.held && { ...task.held, why: `On hold for ${name}` },
    ].filter(Boolean);
    const others = freeSlots(applianceOfCase(task.case_id)).filter((s) => !theirs.some((t) => t.day === s.day && t.window === s.window));
    const choices = [...theirs, ...others];
    return html`<div class="decide">
      <fieldset>
        <legend>${choices.length ? `New time for ${name}` : "No free slot for this appliance on either day."}</legend>
        ${choices.map(
          (s) => html`<label class="choice">
            <input type="radio" name="slot" checked=${sameSlot(picked, s)} onChange=${() => setPicked(s)} />
            <span>${DAYS[s.day]}, ${HOURS[s.window]}</span>
            <small>${s.why ?? s.technician}</small>
          </label>`,
        )}
      </fieldset>
      ${noteField}
      <div class="row">
        <${WorkButton} kind="primary" disabled=${!picked} onClick=${resolve("move", picked)}>Move the visit<//>
        <${Button} onClick=${() => setMode(null)}>Go back<//>
      </div>
    </div>`;
  }

  if (mode === "free") {
    return html`<div class="decide" role="group" aria-label="Free the slot">
      <p>
        ${isOffer ? `${name} will not get this slot. ` : `This cancels the visit for ${name}. `}
        ${state.board.closed
          ? "The day is closed, so nobody on the waiting list is asked."
          : (kept || ranOut) && `${slotText(slot)} is then offered to the first person on the waiting list who fits, if ${kept ? "there is one" : "it is still free"}.`}
      </p>
      ${noteField}
      <div class="row">
        <${WorkButton} kind="primary" onClick=${resolve("free")}>Free the slot<//>
        <${Button} onClick=${() => setMode(null)}>Go back<//>
      </div>
    </div>`;
  }

  return html`<div class="decide">
    ${slot && html`<p>${kept ? `${withWhom(slot)} is still kept for ${name}.` : `${slotText(slot)} is no longer kept for ${name}. ${ranOut ? "Somebody else can take it now." : "It goes to the next person who fits."}`}</p>`}
    ${noteField}
    <div class="row">
      <${WorkButton} kind="primary" onClick=${resolve("keep")}>${isOffer ? "Give them the slot" : "Keep the slot"}<//>
      ${!isOffer && html`<${Button} onClick=${() => setMode("move")}>Move<//>`}
      <${Button} disabled=${!slot} onClick=${() => setMode("free")}>Free<//>
    </div>
  </div>`;
}
