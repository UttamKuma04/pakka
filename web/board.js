// Small questions the pages ask about the board.

import { state } from "./store.js";

export const callLink = (caseId) => `#/calls/${encodeURIComponent(caseId)}`;
/** The server gives a visit this id once it is called. Before that, only the page uses it. */
export const caseIdOf = (visit) => visit.case_id ?? `call-${visit.id}`;
export const notCalled = (visit) => !visit.case_status || visit.case_status === "ready";

export const openTasks = () =>
  state.board.tasks.filter((t) => t.status === "open").sort((a, b) => b.urgent - a.urgent || a.id - b.id);

/** The slot a call is about: the visit's own slot, or the one being offered. */
export function slotOfCase(caseId) {
  const { visits, offers, technicians } = state.board;
  const slot = visits.find((v) => v.case_id === caseId)?.slot ?? offers.find((o) => o.case_id === caseId)?.slot;
  if (!slot) return null;
  const holder = technicians.find((t) => t.cells[slot.day].some((c) => c.window === slot.window && c.case_id === caseId));
  return { ...slot, technician: slot.technician ?? holder?.name };
}

export function applianceOfCase(caseId) {
  const { visits, offers, waiting } = state.board;
  const offer = offers.find((o) => o.case_id === caseId);
  return (visits.find((v) => v.case_id === caseId) ?? waiting.find((w) => w.id === offer?.waiting_id))?.appliance;
}

/** Free times on both days with somebody who repairs this appliance. */
export const freeSlots = (appliance) =>
  state.board.days.flatMap(({ label }) =>
    state.board.windows.flatMap((window) => {
      const free = state.board.technicians.find(
        (t) => t.skills.includes(appliance) && t.cells[label].some((c) => c.window === window && c.state === "open"),
      );
      return free ? [{ day: label, window, technician: free.name }] : [];
    }),
  );

/** The call to make now: freed slots first, then visits by time, then people who did not answer. */
export function nextCall() {
  const { offers } = state.board;
  const offer = offers.find((o) => o.result === "asking" && o.case_status === "ready");
  if (offer) return { caseId: offer.case_id, name: offer.customer };
  const visits = state.board.visits.toSorted((a, b) => (a.slot?.window ?? 99) - (b.slot?.window ?? 99));
  const visit = visits.find(notCalled) ?? visits.find((v) => v.case_status === "retry");
  return visit ? { caseId: caseIdOf(visit), name: visit.customer } : null;
}

export const callOrder = () => [...state.board.visits.map(caseIdOf), ...state.board.offers.map((o) => o.case_id)];
