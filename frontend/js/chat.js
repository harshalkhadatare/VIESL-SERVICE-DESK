// 💬 Chats — ticket conversations in a WhatsApp-style panel (top bar, next to the bell).
// The chat list = tickets with messages, newest first, red count of chats with new messages.
// Tap a chat → the conversation (bubbles, date chips, reply box). "Open ticket" goes to the full ticket page.
import { api } from "./api.js";
import { $, $$, html, mount, icon, errorToast, debounce } from "./ui.js";
import { state } from "./state.js";

let panel = null, btn = null, view = "list", openNumber = null, filter = "all", q = "", timer = null, count = 0;
let lastThread = null, loadingList = false;

const tz = () => state.me?.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone;
const dayKey = (d) => new Date(d).toLocaleDateString("en-CA", { timeZone: tz() });
const timeOf = (d) => new Date(d).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", hour12: true, timeZone: tz() }).toLowerCase();

/** WhatsApp list time: 4:05 pm today, "Yesterday", weekday this week, else 12/12/2026. */
function listTime(d) {
  const k = dayKey(d), today = dayKey(new Date()), yest = dayKey(Date.now() - 86400000);
  if (k === today) return timeOf(d);
  if (k === yest) return "Yesterday";
  if (Date.now() - new Date(d) < 6 * 86400000) return new Date(d).toLocaleDateString("en-IN", { weekday: "long", timeZone: tz() });
  return new Date(d).toLocaleDateString("en-IN", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: tz() });
}
function dayChip(d) {
  const k = dayKey(d);
  if (k === dayKey(new Date())) return "Today";
  if (k === dayKey(Date.now() - 86400000)) return "Yesterday";
  return new Date(d).toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric", timeZone: tz() });
}
// each chat gets its own avatar colour (stable per ticket)
const PALETTE = ["#25a35a", "#1f8fd6", "#8e57d8", "#e0791d", "#d6336c", "#0f9d9a", "#5c6bc0", "#c2410c"];
const colourOf = (s) => PALETTE[[...s].reduce((a, ch) => (a * 31 + ch.charCodeAt(0)) >>> 0, 7) % PALETTE.length];
const NAMECOL = ["#1f8fd6", "#d6336c", "#8e57d8", "#e0791d", "#0f9d9a", "#c2410c"];
const nameColour = (id) => NAMECOL[(id || 0) % NAMECOL.length];
const deskTag = (d) => (d === "erp" ? "ERP" : d === "both" ? "IT+" : "IT");

const TICKS = html`<svg class="wa-ticks" viewBox="0 0 16 11" aria-label="Sent"><path d="M11.07.65 4.4 7.32 1.93 4.85.87 5.9l3.53 3.54 7.73-7.73zM15.13.65 8.46 7.32l-.53-.53-1.06 1.06 1.59 1.6 7.73-7.74z" fill="currentColor"/></svg>`;
const CHAT_ICON = html`<svg viewBox="0 0 24 24" aria-hidden="true" class="wa-ic"><path d="M12 2.2A9.8 9.8 0 0 0 3.6 17l-1.3 4.8 4.9-1.3A9.8 9.8 0 1 0 12 2.2zm0 1.8a8 8 0 1 1-4.1 14.9l-.3-.2-2.9.8.8-2.8-.2-.3A8 8 0 0 1 12 4z" fill="currentColor"/><path d="M8.2 9.4h7.6M8.2 12.6h5.2" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>`;

export function chatIcon() { return CHAT_ICON; }

/** The red number on the chat icon (number of chats with new messages). */
export function setChatCount(n) {
  const prev = count;
  count = Number(n) || 0;
  const b = $("#chat-count");
  if (b) { b.textContent = count > 99 ? "99+" : String(count); b.hidden = !count; }
  if (btn) btn.setAttribute("aria-label", count ? `Chats, ${count} with new messages` : "Chats");
  if (panel && view === "list" && count !== prev) loadList(true);
}

export function setupChat(button) {
  btn = button;
  btn.addEventListener("click", (e) => { e.stopPropagation(); panel ? close() : open(); });
  document.addEventListener("click", (e) => {
    if (!e.target.isConnected) return;          // the click redrew the panel (e.g. opening a chat) — not "outside"
    if (panel && !panel.contains(e.target) && !btn.contains(e.target) && !e.target.closest(".modal, .toast")) close();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !panel) return;
    if (view === "thread") { showList(); } else close();
  });
  window.addEventListener("hashchange", () => close());
}

function open() {
  panel = document.createElement("div");
  panel.className = "wa-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Chats");
  const r = btn.getBoundingClientRect();
  panel.style.top = `${Math.round(r.bottom + 8)}px`;
  panel.style.right = `${Math.max(8, Math.round(window.innerWidth - r.right - 60))}px`;
  document.body.appendChild(panel);
  btn.setAttribute("aria-expanded", "true");
  document.body.classList.add("wa-open");
  view = "list"; openNumber = null;
  drawShell();
  loadList();
  clearInterval(timer);
  timer = setInterval(() => {
    if (document.hidden || !panel) return;
    if (view === "thread" && openNumber) loadThread(openNumber, true); else loadList(true);
  }, 10000);
}

function close() {
  clearInterval(timer);
  panel?.remove(); panel = null; view = "list"; openNumber = null; lastThread = null;
  btn?.setAttribute("aria-expanded", "false");
  document.body.classList.remove("wa-open");
}

// ------------------------------------------------------------------ chat list
function drawShell() {
  mount(panel, html`
    <div class="wa-list-view">
      <div class="wa-head"><b>Chats</b><span class="spacer"></span>
        <button class="wa-icon-btn" data-close title="Close" aria-label="Close">${icon("x")}</button></div>
      <div class="wa-search">${icon("search")}<input type="search" id="wa-q" placeholder="Search ticket no., subject or message" value="${q}" autocomplete="off"></div>
      <div class="wa-chips"><button data-f="all" class="${filter === "all" ? "on" : ""}">All</button><button data-f="unread" class="${filter === "unread" ? "on" : ""}">Unread</button></div>
      <div class="wa-list" id="wa-list"><div class="wa-empty">Loading chats…</div></div>
    </div>`);
  $("[data-close]", panel).addEventListener("click", close);
  $("#wa-q", panel).addEventListener("input", debounce((e) => { q = e.target.value.trim(); loadList(); }, 250));
  $$("[data-f]", panel).forEach((b) => b.addEventListener("click", () => {
    filter = b.dataset.f; $$("[data-f]", panel).forEach((x) => x.classList.toggle("on", x === b)); loadList();
  }));
  setTimeout(() => { if (window.innerWidth > 700) $("#wa-q", panel)?.focus(); }, 30);
}

async function loadList(quiet = false) {
  if (!panel || loadingList) return;
  loadingList = true;
  try {
    const r = await api.get("/chats", { ...(q ? { q } : {}), unread_only: filter === "unread", limit: 80 });
    count = r.unread_chats; const b = $("#chat-count");
    if (b) { b.textContent = count > 99 ? "99+" : String(count); b.hidden = !count; }
    const box = $("#wa-list", panel);
    if (!box) return;
    const st = box.scrollTop;
    mount(box, r.items.length ? r.items.map(row) : html`<div class="wa-empty">${icon("inbox")}
      <b>${filter === "unread" ? "No unread chats" : q ? "No chats match your search" : "No chats yet"}</b>
      <span>${filter === "unread" ? "You're all caught up." : "When someone replies on a ticket, the conversation shows up here."}</span></div>`);
    box.scrollTop = st;
    $$("[data-chat]", box).forEach((a) => a.addEventListener("click", () => openThread(a.dataset.chat)));
  } catch (e) { if (!quiet) errorToast(e); }
  finally { loadingList = false; }
}

function row(c) {
  const who = c.last.mine ? html`${TICKS}<span class="wa-you">You:</span> ` : html`<span class="wa-from">${c.last.author.split(" ")[0]}:</span> `;
  return html`<button type="button" class="wa-row ${c.unread ? "unread" : ""}" data-chat="${c.number}">
    <span class="wa-av" style="background:${colourOf(c.number)}">${icon("ticket")}<i>${deskTag(c.desk)}</i></span>
    <span class="wa-mid">
      <span class="wa-l1"><b class="wa-name">${c.number}</b><span class="wa-subj">${c.subject}</span><span class="wa-time">${listTime(c.last.at)}</span></span>
      <span class="wa-l2"><span class="wa-prev">${c.last.internal ? html`<span class="wa-lock">${icon("lock")}</span>` : ""}${who}${c.last.body}</span>
        ${c.unread ? html`<span class="wa-badge">${c.unread > 99 ? "99+" : c.unread}</span>` : c.closed ? html`<span class="wa-closed">Closed</span>` : ""}</span>
    </span></button>`;
}

function showList() {
  view = "list"; openNumber = null; lastThread = null;
  drawShell(); loadList();
}

// ------------------------------------------------------------------ one conversation
async function openThread(number) {
  view = "thread"; openNumber = number; lastThread = null;
  mount(panel, html`<div class="wa-thread"><div class="wa-thead"><button class="wa-icon-btn" data-back aria-label="Back to chats">${icon("arrowLeft")}</button>
    <span class="wa-av sm" style="background:${colourOf(number)}">${icon("ticket")}</span><span class="wa-tt"><b>${number}</b><span>Loading…</span></span></div>
    <div class="wa-body"><div class="wa-empty">Loading…</div></div></div>`);
  $("[data-back]", panel).addEventListener("click", showList);
  await loadThread(number);
}

async function loadThread(number, quiet = false) {
  try {
    const t = await api.get(`/chats/${encodeURIComponent(number)}`);
    if (!panel || openNumber !== number) return;
    const sig = `${t.messages.length}.${t.messages.at(-1)?.id}.${t.status_code}`;
    if (lastThread && lastThread.sig === sig) return;          // nothing new — keep what's on screen (and the draft)
    const draft = $("#wa-text", panel)?.value || "";
    const first = !lastThread;
    lastThread = { sig };
    drawThread(t, draft, first);
    refreshCountSoon();
  } catch (e) { if (!quiet) { errorToast(e); showList(); } }
}

function drawThread(t, draft, first) {
  let lastDay = "", lastAuthor = null;
  const msgs = [];
  for (const m of t.messages) {
    const d = dayKey(m.at);
    if (d !== lastDay) { msgs.push(html`<div class="wa-day"><span>${dayChip(m.at)}</span></div>`); lastDay = d; lastAuthor = null; }
    const cont = lastAuthor === (m.author?.id ?? 0) && !m.internal;
    lastAuthor = m.author?.id ?? 0;
    msgs.push(html`<div class="wa-msg ${m.mine ? "out" : "in"} ${m.internal ? "internal" : ""} ${cont ? "cont" : ""}">
      <div class="wa-bubble">
        ${!m.mine && !cont ? html`<div class="wa-sender" style="color:${nameColour(m.author?.id)}">${m.author?.name || "System"}${m.author_role === "it" ? html` <em>· IT</em>` : ""}</div>` : ""}
        ${m.internal ? html`<div class="wa-int">${icon("lock")} Internal note — IT only</div>` : ""}
        <span class="wa-text">${m.body}</span>
        <span class="wa-meta">${timeOf(m.at)}${m.mine ? TICKS : ""}</span>
      </div></div>`);
  }
  const statusCls = t.closed ? "closed" : t.status_code === "RESOLVED" ? "resolved" : "";
  mount(panel, html`<div class="wa-thread">
    <div class="wa-thead">
      <button class="wa-icon-btn" data-back aria-label="Back to chats">${icon("arrowLeft")}</button>
      <span class="wa-av sm" style="background:${colourOf(t.number)}">${icon("ticket")}<i>${deskTag(t.desk)}</i></span>
      <span class="wa-tt"><b>${t.number} · ${t.subject}</b><span><span class="wa-st ${statusCls}">${t.status}</span> · ${t.priority} · ${t.assignee ? `IT: ${t.assignee.name}` : "Not assigned yet"}</span></span>
      <a class="wa-icon-btn" href="#/tickets/${t.number}" title="Open the full ticket" aria-label="Open the full ticket">${icon("external")}</a>
    </div>
    <div class="wa-body" id="wa-body">${msgs.length ? msgs : html`<div class="wa-day"><span>No messages yet</span></div>`}</div>
    ${t.can_reply ? html`<form class="wa-compose" id="wa-form">
        <textarea id="wa-text" rows="1" placeholder="Type a message" maxlength="8000" aria-label="Message"></textarea>
        <button class="wa-send" type="submit" aria-label="Send" title="Send (Enter)">${icon("send")}</button></form>`
      : html`<div class="wa-readonly">${icon("lock")} ${t.closed ? "This ticket is closed — raise a new ticket or ask IT to reopen it." : "You can read this conversation but not reply here."}</div>`}
  </div>`);
  $("[data-back]", panel).addEventListener("click", showList);
  const body = $("#wa-body", panel);
  body.scrollTop = body.scrollHeight;
  const ta = $("#wa-text", panel);
  if (!ta) return;
  ta.value = draft;
  const grow = () => { ta.style.height = "auto"; ta.style.height = `${Math.min(120, ta.scrollHeight)}px`; };
  ta.addEventListener("input", grow); grow();
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#wa-form", panel).requestSubmit(); } });
  $("#wa-form", panel).addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = ta.value.trim();
    if (!text) return;
    const send = $(".wa-send", panel); send.disabled = true;
    try {
      await api.post(`/chats/${encodeURIComponent(t.number)}`, { body: text });
      ta.value = ""; lastThread = null;
      await loadThread(t.number, true);
      $("#wa-text", panel)?.focus();
    } catch (ex) { errorToast(ex); send.disabled = false; }
  });
  if (first && window.innerWidth > 700) ta.focus();
}

const refreshCountSoon = debounce(async () => {
  try { const r = await api.get("/chats", { unread_only: true, limit: 1 }); setChatCountOnly(r.unread_chats); } catch { /* ignore */ }
}, 400);
function setChatCountOnly(n) {
  count = Number(n) || 0;
  const b = $("#chat-count");
  if (b) { b.textContent = count > 99 ? "99+" : String(count); b.hidden = !count; }
}
