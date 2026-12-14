// Live updates: the open page refreshes by itself when something changes — no need to press refresh.
//
// One small request ("has anything changed?") every 10 s while a ticket or task is open, every 30 s on other
// pages, never while the tab is hidden, and at once when the person comes back to the tab. The server answers
// with short stamps; a page only reloads its data when its stamp changes. The same request feeds the bell.
import { api } from "./api.js";

const FAST = 10000, SLOW = 30000;
const watchers = new Set();
let timer = null, running = false, unreadHandler = null, started = false;

/** Called with {desk, tasks} unread counts after every check. */
export function onUnread(fn) { unreadHandler = fn; }

/** Something is open that a redraw would disturb (a dialog, an open menu): wait for the next check. */
function interfering() {
  if (document.querySelector(".modal-backdrop") || document.body.classList.contains("vw-open")) return true;
  for (const m of document.querySelectorAll(".menu")) if (m.offsetParent !== null && !m.hidden) return true;
  const sel = window.getSelection?.();
  return !!(sel && !sel.isCollapsed && String(sel).trim());   // the person is selecting text to copy
}

/**
 * Watch what a page shows. spec: {ticket: "IT-26-000001"} | {task: "TSK-…"} | {tickets: true} | {tasks: true}.
 * onChange() runs when the server's stamp differs from the last one seen (not on the first check).
 * Returns {stop, sync}: stop() when the page closes; sync() after the page reloaded itself (own action),
 * so that change does not trigger a second reload.
 */
export function watch(spec, onChange) {
  const w = { spec, onChange, last: null, busy: false };
  watchers.add(w);
  schedule();
  check();
  return {
    stop() { watchers.delete(w); schedule(); },
    async sync() { try { w.last = stampFor(w, await api.get("/live", query([w]))); } catch { /* next check */ } },
  };
}

function query(list) {
  const q = {};
  for (const { spec } of list) {
    if (spec.ticket) q.ticket = spec.ticket;
    if (spec.task) q.task = spec.task;
    if (spec.tickets) q.tickets = true;
    if (spec.tasks) q.tasks = true;
  }   // spec.unread needs no parameter: every answer has the unread counts
  return q;
}
const stampFor = (w, r) => JSON.stringify(Object.keys(w.spec).map((k) => r[k]));

async function check() {
  if (!started || running || document.hidden) return;
  running = true;
  try {
    const list = [...watchers];
    const r = await api.get("/live", query(list));
    unreadHandler?.(r.unread, r.chats);
    for (const w of list) {
      const stamp = stampFor(w, r);
      if (w.last === null) { w.last = stamp; continue; }
      if (stamp === w.last || w.busy || !watchers.has(w)) continue;
      if (interfering()) continue;          // keep the old stamp: try again on the next check
      w.busy = true;
      try { await w.onChange(); w.last = stamp; } catch { /* keep the old stamp: retry next time */ }
      finally { w.busy = false; }
    }
  } catch { /* offline or signed out: the next check tries again */ }
  finally { running = false; }
}

function schedule() {
  clearInterval(timer);
  if (!started) return;
  const fast = [...watchers].some((w) => w.spec.ticket || w.spec.task);
  timer = setInterval(() => check(), fast ? FAST : SLOW);
}

/** Start after sign-in; stop on sign-out. */
export function startLive() { started = true; schedule(); check(); }
export function stopLive() { started = false; clearInterval(timer); watchers.clear(); }

document.addEventListener("visibilitychange", () => { if (!document.hidden) check(); });
window.addEventListener("focus", () => check());
window.addEventListener("online", () => check());

/**
 * Redraw a page without losing what the person was doing: text typed in any box, ticked boxes and chosen
 * options, which box had the cursor (and where in it), and how far the page was scrolled.
 */
export async function keepState(view, redraw) {
  const key = (el) => el.id ? `#${el.id}` : el.name ? `${el.form?.id || ""}|${el.name}` : null;
  const saved = new Map();
  for (const el of view.querySelectorAll("input, textarea, select")) {
    const k = key(el);
    if (!k || el.type === "file" || el.type === "hidden") continue;
    const changed = el.type === "checkbox" || el.type === "radio" ? el.checked !== el.defaultChecked
      : el.tagName === "SELECT" ? [...el.options].some((o) => o.selected !== o.defaultSelected)
        : el.value !== el.defaultValue;
    if (changed) saved.set(`${k}|${el.type === "radio" ? el.value : ""}`, el.type === "checkbox" || el.type === "radio" ? el.checked : el.value);
  }
  const active = document.activeElement && view.contains(document.activeElement) ? document.activeElement : null;
  const focusKey = active ? key(active) : null;
  const caret = active && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
  const y = window.scrollY;
  await redraw();
  for (const el of view.querySelectorAll("input, textarea, select")) {
    const k = key(el);
    if (!k) continue;
    const v = saved.get(`${k}|${el.type === "radio" ? el.value : ""}`);
    if (v === undefined) continue;
    if (el.type === "checkbox" || el.type === "radio") el.checked = v; else el.value = v;
    el.dispatchEvent(new Event("input", { bubbles: true }));   // e.g. enable a Send button that depends on text
  }
  if (focusKey) {
    const el = [...view.querySelectorAll("input, textarea, select")].find((e) => key(e) === focusKey);
    if (el) {
      el.focus({ preventScroll: true });
      try { if (caret) el.setSelectionRange(caret[0], caret[1]); } catch { /* not a text box */ }
    }
  }
  window.scrollTo(0, y);
}
