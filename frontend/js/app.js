import { api, refreshSession, setSessionLostHandler } from "./api.js";
import { state, loadMe, can, isStaff, roleLabel, resetState, catalog } from "./state.js";
import { $, $$, html, mount, icon, brandMark, initials, toast, errorToast, openModal, busy, debounce, esc, realEmail, matchLine,
  setTimezone, showFieldErrors } from "./ui.js";
import * as loginPage from "./pages/login.js";
import * as dashboardPage from "./pages/dashboard.js";
import * as ticketsPage from "./pages/tickets.js";
import * as newTicketPage from "./pages/new-ticket.js";
import * as detailPage from "./pages/ticket-detail.js";
import * as kbPage from "./pages/kb.js";
import * as guidePage from "./pages/guide.js";
import * as notificationsPage from "./pages/notifications.js";
import * as adminPage from "./pages/admin.js";
import * as annPage from "./pages/announcements.js";
import * as slaPage from "./pages/sla.js";
import * as ratingsPage from "./pages/ratings.js";
import * as tasksPage from "./pages/tasks.js";
import { openThemeMenu } from "./theme.js";
import { setupChat, setChatCount, chatIcon } from "./chat.js";

import { brand, loadBrand } from "./brand.js";
import { startLive, stopLive, onUnread } from "./live.js";
import * as pwa from "./pwa.js";

const ROUTES = [
  [/^\/?$/, dashboardPage.render, "dashboard"],
  [/^\/tickets\/new$/, newTicketPage.render, "new"],
  // IT-26-000001 · ERP-26-000001 · ITERP-26-000001 (and the older IT-2026-000001)
  [/^\/tickets\/([A-Z]{2,5}-\d{2,4}-\d{6})$/, detailPage.render, "tickets"],
  [/^\/tickets\/([A-Z]{2,5}-\d{2,4}-\d{6})\/files$/, (v, p, q) => detailPage.render(v, p, { ...q, files: "1" }), "tickets"],
  [/^\/tickets$/, ticketsPage.render, "tickets"],
  [/^\/kb\/guide$/, guidePage.render, "guide"],
  [/^\/kb\/(\d+)$/, kbPage.renderArticle, "kb"],
  [/^\/kb$/, kbPage.render, "kb"],
  [/^\/notifications$/, notificationsPage.render, "notifications"],
  [/^\/sla$/, slaPage.render, "dashboard", "dashboard.ops"],
  [/^\/ratings$/, ratingsPage.render, "dashboard", "dashboard.ops"],
  [/^\/tasks$/, tasksPage.renderOverview, "tasks-home"],
  [/^\/tasks\/list$/, tasksPage.renderList, "tasks-list"],
  [/^\/tasks\/new$/, tasksPage.renderNew, "tasks-new"],
  [/^\/tasks\/performance$/, tasksPage.renderPerformance, "tasks-performance"],
  [/^\/tasks\/analytics$/, tasksPage.renderAnalytics, "tasks-analytics"],
  [/^\/tasks\/(TSK-[\w-]+)$/, tasksPage.renderDetail, "tasks-list"],
  [/^\/admin\/users$/, adminPage.renderUsers, "users", "user.manage"],
  [/^\/admin\/audit$/, adminPage.renderAudit, "audit", "audit.view"],
  [/^\/admin\/email$/, adminPage.renderEmail, "email", "settings.manage"],
  [/^\/admin\/announcements$/, annPage.renderAdmin, "announcements", "ticket.manage_all"],
];

let cleanup = null;
let pollTimer = null;
let annTimer = null;
let landed = false;   // the first page after signing in follows the person's Tasks / IT desk preference

function parseHash() {
  const h = location.hash.replace(/^#/, "") || "/";
  const [path, qs] = h.split("?");
  return { path, query: Object.fromEntries(new URLSearchParams(qs || "")) };
}
export function navigate(path) { location.hash = path; }

// ------------------------------------------------------------------ tasks area
// Management (and IT admins, as Task admins) switch between "Tasks" and "IT Service Desk" at the top.
const switchable = () => !!(state.tasks?.has_access);      // MD, IT admins, Managers L1/L2 — not employees
// After signing in: IT administrators, Managers L1 / L2 and employees always start in the IT Service Desk.
// Only the Managing Director starts in Tasks (unless they last used the IT Service Desk).
const prefersTasks = () => {
  if (!state.me?.roles?.includes("top_management")) return false;
  try { return (localStorage.getItem("sd-area") || "tasks") === "tasks"; } catch { return true; }
};

function tasksNav() {
  const t = state.tasks || {};
  if (!t.has_access) return "";
  return html`<nav class="nav nav-tasks">
    <div class="nav-section">Tasks</div>
    ${t.can_assign ? navLink("/tasks", "tasks-home", "home", "Overview") : ""}
    ${navLink("/tasks/list?preset=ongoing", "tasks-ongoing", "columns", "Tasks")}
    ${t.can_assign ? navLink("/tasks/list?preset=by_me", "tasks-by_me", "send", "Assigned by me") : ""}
    ${navLink("/tasks/list?preset=to_me", "tasks-to_me", "target", "My tasks", html`<span class="count" id="nav-mytasks2" hidden></span>`)}
    ${t.sees_all ? navLink("/tasks/list?preset=all", "tasks-all", "list", "Whole company") : ""}
    ${t.can_assign ? navLink("/tasks/new", "tasks-new", "plus", "Assign a task") : ""}
    ${navLink("/tasks/performance", "tasks-performance", "target", "Performance")}
    ${navLink("/tasks/analytics", "tasks-analytics", "activity", "Analytics")}
    ${navLink("/notifications?area=tasks", "tasks-notifications", "bell", "Notifications", html`<span class="count" id="nav-unread-t" hidden></span>`)}
    <div class="nav-section">Switch</div>
    <a href="#/" data-mode-go="desk">${icon("ticket")}<span>IT Service Desk</span></a>
    <button type="button" class="side-theme" data-theme-open>${icon("palette")}<span>Colours & dark mode</span></button>
  </nav>`;
}

export async function refreshTaskAccess() {
  try {
    state.tasks = await api.get("/tasks/me");
    const n = state.tasks.open_assigned_to_me;
    for (const id of ["nav-mytasks", "nav-mytasks2"]) { const el = $(`#${id}`); if (el) { el.textContent = n; el.hidden = !n; } }
  } catch { /* ignore */ }
}

// ------------------------------------------------------------------ shell
function navLink(href, key, ic, label, extra = "") {
  return html`<a href="#${href}" data-nav="${key}">${icon(ic)}<span>${label}</span>${extra}</a>`;
}

function renderShell() {
  const me = state.me;
  const app = $("#app");
  mount(app, html`
  <div class="shell" id="shell">
    <aside class="sidebar" aria-label="Main navigation">
      <div class="brand brand-full"><div class="brand-logo"><img src="/static/assets/logo-full.png" alt="Vision — #NewBharat #NewVision" width="640" height="599"></div>
        <div class="brand-name"><span class="only-desk">IT Service Desk</span><span class="only-tasks">Task Management</span></div><div class="brand-sub">${brand.short}</div></div>
      ${tasksNav()}
      <nav class="nav nav-desk">
        <div class="nav-section">Workspace</div>
        ${navLink("/", "dashboard", "home", isStaff() || can("dashboard.ops") ? "Dashboard" : "Home")}
        ${navLink("/tickets", "tickets", "ticket", isStaff() || can("ticket.view_all") ? "Tickets" : "My tickets")}
        ${navLink("/tickets/new", "new", "plus", "Raise a ticket")}
        ${navLink("/notifications", "notifications", "bell", "Notifications", html`<span class="count" id="nav-unread" hidden></span>`)}
        ${!switchable() && state.tasks?.has_tasks ? navLink("/tasks/list?preset=to_me", "tasks-to_me", "target", "My tasks", html`<span class="count" id="nav-mytasks" hidden></span>`) : ""}
        <div class="nav-section">Self-service</div>
        ${navLink("/kb", "kb", "book", "Knowledge base")}
        ${navLink("/kb/guide", "guide", "info", "How to use")}
        ${can("user.manage") || can("audit.view") || can("ticket.manage_all") ? html`<div class="nav-section">Administration</div>` : ""}
        ${can("user.manage") ? navLink("/admin/users", "users", "users", "Users & roles") : ""}
        ${can("ticket.manage_all") ? navLink("/admin/announcements", "announcements", "megaphone", "Announcements") : ""}
        ${can("settings.manage") ? navLink("/admin/email", "email", "mail", "Email notifications") : ""}
        ${can("audit.view") ? navLink("/admin/audit", "audit", "shield", "Audit log") : ""}
        <button type="button" class="side-theme" id="side-theme">${icon("palette")}<span>Colours & dark mode</span></button>
      </nav>
      <div class="sidebar-foot sidebar-copy"><span class="made-by">Designed and Developed by VIESL IT team.</span>© 2026 Service Desk.<br>All rights reserved.</div>
    </aside>
    <div class="main">
      <header class="topbar">
        <button class="icon-btn menu-btn" id="menu-btn" aria-label="Open navigation">${icon("menu")}</button>
        <div class="company-title" title="${brand.name}">${brand.name}</div>
        ${switchable() ? html`<div class="mode-switch" role="tablist" aria-label="Switch area">
          <a href="#/tasks" data-mode-go="tasks" role="tab">${icon("target")}<span>Tasks</span></a>
          <a href="#/" data-mode-go="desk" role="tab">${icon("ticket")}<span>IT Service Desk</span></a></div>` : ""}
        <div class="search" role="search">
          ${icon("search")}
          <input type="search" id="global-search" placeholder="${isStaff() ? "Search anything — tickets, text, files, employees…  ( / )" : "Search tickets, text, files, articles…  ( / )"}" autocomplete="off"
            aria-label="Search tickets and knowledge articles">
          <div class="search-results" id="search-results" hidden></div>
        </div>
        <div class="topbar-right">
          <button class="icon-btn search-btn" id="search-btn" aria-label="Search" title="Search">${icon("search")}</button>
          <a class="icon-btn" href="#/notifications" id="bell-link" aria-label="Notifications" title="Notifications">${icon("bell")}
            <span class="dot-count" id="bell-count" hidden></span></a>
          <button class="icon-btn chat-btn" id="chat-btn" aria-label="Chats" title="Chats — ticket conversations" aria-haspopup="dialog" aria-expanded="false">${chatIcon()}
            <span class="dot-count" id="chat-count" hidden></span></button>
          <button class="user-chip" id="user-btn" aria-haspopup="menu" aria-expanded="false">
            <span class="avatar">${initials(me.full_name)}</span>
            <span class="who"><b>${me.full_name}</b><span>${roleLabel()}${me.employee_code ? ` · ${me.employee_code}` : ""}</span></span>
          </button>
        </div>
      </header>
      <div id="ann-bar" class="ann-bar" aria-live="polite"></div>
      <div id="app-tip"></div>
      <main class="content" id="view" tabindex="-1"></main>
      <nav class="bottom-nav only-tasks-flex" aria-label="Quick navigation (tasks)">
        <a href="#/tasks" data-nav="tasks-home">${icon("home")}<span>Home</span></a>
        <a href="#/tasks/list" data-nav="tasks-list">${icon("list")}<span>Tasks</span></a>
        ${state.tasks?.can_assign ? html`<a href="#/tasks/new" data-nav="tasks-new" class="bn-raise">${icon("plus")}<span>Assign</span></a>` : ""}
        <a href="#/notifications?area=tasks" data-nav="tasks-notifications">${icon("bell")}<span>Alerts</span><span class="bn-count" id="bn-unread-t" hidden></span></a>
        <button type="button" class="bn-more">${icon("menu")}<span>Menu</span></button>
      </nav>
      <nav class="bottom-nav only-desk-flex" aria-label="Quick navigation">
        <a href="#/" data-nav="dashboard">${icon("home")}<span>Home</span></a>
        <a href="#/tickets" data-nav="tickets">${icon("ticket")}<span>Tickets</span></a>
        <a href="#/tickets/new" data-nav="new" class="bn-raise">${icon("plus")}<span>Raise</span></a>
        <a href="#/notifications" data-nav="notifications">${icon("bell")}<span>Alerts</span><span class="bn-count" id="bn-unread" hidden></span></a>
        <button type="button" id="bn-more" class="bn-more">${icon("menu")}<span>Menu</span></button>
      </nav>
      <div class="nav-scrim" id="nav-scrim"></div>
    </div>
  </div>`);

  // ☰: on phones it slides the menu in and out; on computers it hides/shows the left panel (remembered)
  const wide = () => window.matchMedia("(min-width: 981px)").matches;
  try { if (localStorage.getItem("sd-sidebar") === "hidden") $("#shell").classList.add("sb-hidden"); } catch { /* private mode */ }
  $("#menu-btn").addEventListener("click", () => {
    const shell = $("#shell");
    if (!wide()) return shell.classList.toggle("nav-open");
    const hidden = shell.classList.toggle("sb-hidden");
    try { localStorage.setItem("sd-sidebar", hidden ? "hidden" : "shown"); } catch { /* private mode */ }
    $("#menu-btn").setAttribute("aria-label", hidden ? "Show the menu" : "Hide the menu");
    window.dispatchEvent(new Event("resize"));      // charts re-fit the new width
  });
  $$(".bn-more").forEach((b) => b.addEventListener("click", () => $("#shell").classList.toggle("nav-open")));
  $$("[data-mode-go]").forEach((a) => a.addEventListener("click", () => { try { localStorage.setItem("sd-area", a.dataset.modeGo); } catch { /* */ } }));
  $("#nav-scrim").addEventListener("click", () => $("#shell").classList.remove("nav-open"));
  $$("#side-theme, [data-theme-open]").forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); $("#shell").classList.remove("nav-open"); setTimeout(() => openThemeMenu($("#user-btn")), 50); }));
  $("#search-btn").addEventListener("click", () => {
    const open = $("#shell").classList.toggle("search-open");
    if (open) setTimeout(() => $("#global-search")?.focus(), 30);
  });
  $(".sidebar").addEventListener("click", (e) => { if (e.target.closest("a")) $("#shell").classList.remove("nav-open"); });
  setupUserMenu();
  setupChat($("#chat-btn"));
  annPage.loadBanner();
  clearInterval(annTimer);
  annTimer = setInterval(() => { if (!document.hidden && $("#ann-bar")) annPage.loadBanner(); }, 300000);
  setupSearch();
  pollUnread();
  appTip();
}

// Drop-down menus stay pinned under their button while the page scrolls (the top bar is sticky).
export function anchorMenu(menu, btn) {
  const place = () => {
    const r = btn.getBoundingClientRect();
    menu.style.top = `${Math.round(r.bottom + 8)}px`;
    menu.style.right = `${Math.max(8, Math.round(window.innerWidth - r.right))}px`;
  };
  place();
  requestAnimationFrame(place);
  window.addEventListener("resize", place, { passive: true });
}

function setupUserMenu() {
  const btn = $("#user-btn");
  let menu = null;
  const close = () => { menu?.remove(); menu = null; btn.setAttribute("aria-expanded", "false"); };
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (menu) return close();
    menu = document.createElement("div");
    menu.className = "menu"; menu.setAttribute("role", "menu");
    anchorMenu(menu, btn);
    const me = state.me;
    mount(menu, html`<div class="meta"><b style="color:var(--text)">${me.full_name}</b><br>${realEmail(me.email) || `Employee ID ${me.employee_code}`}<br>
        ${me.department || ""}${me.location ? html` · ${me.location}` : ""}</div><hr>
      ${pwa.isStandalone() ? "" : html`<button role="menuitem" data-act="app">${icon("phone")} Get the phone app</button>`}
      <button role="menuitem" data-act="theme">${icon("palette")} Colours & dark mode</button>
      <button role="menuitem" data-act="notif">${icon("bell")} Phone notifications</button>
      <button role="menuitem" data-act="pw">${icon("key")} Change password</button>
      <button role="menuitem" data-act="out">${icon("logout")} Sign out</button>`);
    document.body.appendChild(menu);
    btn.setAttribute("aria-expanded", "true");
    menu.addEventListener("click", async (ev) => {
      const act = ev.target.closest("[data-act]")?.dataset.act;
      close();
      if (act === "out") await signOut();
      if (act === "pw") changePassword();
      if (act === "app") appModal();
      if (act === "notif") notifModal();
      if (act === "theme") setTimeout(() => openThemeMenu(btn), 0);
    });
  });
  document.addEventListener("click", (e) => { if (menu && !menu.contains(e.target)) close(); });
}

// ------------------------------------------------------------------ phone app + notifications
const SHARE_ICON = html`<svg class="ios-share" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12M7.5 7.5 12 3l4.5 4.5M5 11v9h14v-9" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

function appSteps() {
  if (pwa.isIOS()) {
    return html`<ol class="pwa-steps">
      <li>Open this page in <b>Safari</b> (the blue compass app).</li>
      <li>Tap the <b>Share</b> button ${SHARE_ICON} at the bottom of the screen.</li>
      <li>Scroll down and tap <b>Add to Home Screen</b>, then tap <b>Add</b>.</li>
      <li>Open <b>Service Desk</b> from your home screen and sign in.</li>
      <li>Tap your initials (top right) → <b>Phone notifications</b> → <b>Turn on</b>.</li></ol>`;
  }
  if (pwa.isAndroid()) {
    return html`<ol class="pwa-steps">
      <li>Open this page in <b>Chrome</b>.</li>
      <li>Tap the <b>⋮</b> menu (top right) and choose <b>Install app</b> or <b>Add to Home screen</b>.</li>
      <li>Tap <b>Install</b>. The <b>Service Desk</b> icon appears on your home screen.</li>
      <li>Open it, then tap your initials → <b>Phone notifications</b> → <b>Turn on</b>.</li></ol>`;
  }
  return html`<ol class="pwa-steps">
    <li>In <b>Chrome</b> or <b>Edge</b>, click the install icon at the right end of the address bar
      (or menu <b>⋮</b> → <b>Install Service Desk</b>).</li>
    <li>It opens in its own window and appears in the Start menu.</li>
    <li>Click your name → <b>Phone notifications</b> → <b>Turn on</b> to get pop-ups on this computer.</li></ol>`;
}

function appModal() {
  openModal({
    title: "Get the Service Desk app", subtitle: "Free — no app store needed. Same portal, with its own icon and notifications.",
    body: html`<div class="pwa-hero"><img src="/static/assets/icon-192.png" alt=""><div><b>Service Desk</b><span>Vision Infra · IT</span></div></div>
      ${pwa.canInstallNow() ? html`<button class="btn primary pwa-install" id="pwa-install">${icon("download")} Install the app</button>
        <div class="muted small" style="text-align:center;margin:6px 0 14px">or follow these steps:</div>` : ""}
      ${appSteps()}`,
    actions: html`<button class="btn" data-close>Close</button>`,
    onMount: (el, close) => {
      $("#pwa-install", el)?.addEventListener("click", async () => {
        const r = await pwa.promptInstall();
        if (r === "accepted") { close(); toast("Installed. Open Service Desk from your home screen."); }
      });
    },
  });
}

async function notifModal() {
  const m = openModal({
    title: "Phone notifications",
    subtitle: "Get a pop-up on this device when someone replies, your ticket changes or a task needs you — even when the app is closed.",
    body: html`<div id="pn-body"><div class="muted">Checking…</div></div>`,
    actions: html`<button class="btn" data-close>Close</button>`,
  });
  const box = $("#pn-body", m.el);
  async function draw() {
    const st = await pwa.pushState();
    const text = {
      on: ["ok", "checkCircle", "On for this device", "You'll get notifications here. You can turn them off any time."],
      off: ["neutral", "bell", "Off for this device", "Turn them on to get updates on this device."],
      blocked: ["danger", "alert", "Blocked", "Notifications for this site are blocked in your settings. Allow them for helpdesk.visioninfraindia.com in your phone or browser settings, then come back here."],
      "install-first": ["warn", "phone", "Add the app first", "On iPhone, notifications only work in the app on your home screen."],
      unsupported: ["neutral", "info", "Not available here", "This browser can't show notifications. On a phone, use Chrome (Android) or the installed app (iPhone)."],
    }[st];
    mount(box, html`<div class="pn-state tone-${text[0]}">${icon(text[1])}<div><b>${text[2]}</b><span>${text[3]}</span></div></div>
      ${st === "install-first" ? appSteps() : ""}
      <div class="row" style="gap:8px;margin-top:14px;flex-wrap:wrap">
        ${st === "off" ? html`<button class="btn primary" id="pn-on">${icon("bell")} Turn on</button>` : ""}
        ${st === "on" ? html`<button class="btn" id="pn-test">${icon("send")} Send a test</button><button class="btn" id="pn-off">Turn off</button>` : ""}
      </div>`);
    $("#pn-on", box)?.addEventListener("click", async (e) => {
      busy(e.currentTarget);
      try { await pwa.enablePush(); toast("Notifications are on for this device."); } catch (ex) { toast(ex.message || "Could not turn on notifications.", "err"); }
      draw();
    });
    $("#pn-off", box)?.addEventListener("click", async () => { await pwa.disablePush(); toast("Notifications are off for this device."); draw(); });
    $("#pn-test", box)?.addEventListener("click", async (e) => {
      busy(e.currentTarget);
      try {
        const r = await api.post("/push/test");
        toast(r.delivered ? "Test sent — it should pop up in a few seconds." : "Couldn't reach this device. Turn notifications off and on again.", r.delivered ? "ok" : "err");
      } catch (ex) { errorToast(ex); } finally { busy(e.currentTarget, false); }
    });
  }
  draw();
}

/** Phones only: a small tip to install the app, or (in the app) to turn notifications on. */
async function appTip() {
  const box = $("#app-tip");
  if (!box || !pwa.isPhone() || pwa.tipHidden()) return;
  let msg, btn, act;
  if (!pwa.isStandalone()) {
    msg = "Get the Service Desk app on your phone — one tap from your home screen, with notifications.";
    btn = "How"; act = appModal;
  } else if (await pwa.pushState() === "off") {
    msg = "Turn on notifications to hear about replies and updates, even when the app is closed.";
    btn = "Turn on"; act = notifModal;
  } else return;
  mount(box, html`<div class="app-tip"><img src="/static/assets/icon-192.png" alt=""><span>${msg}</span>
    <button class="btn sm primary" id="tip-go">${btn}</button><button class="icon-btn" id="tip-x" aria-label="Not now">${icon("x")}</button></div>`);
  $("#tip-go", box).addEventListener("click", () => act());
  $("#tip-x", box).addEventListener("click", () => { pwa.hideTip(14); box.textContent = ""; });
  pwa.onPwaChange(async () => { if (await pwa.pushState() === "on" || pwa.isStandalone()) box.textContent = ""; });
}

function changePassword() {
  openModal({
    title: "Change password", subtitle: "Choose any password you like.",
    body: html`<form id="pw-form" class="stack" style="gap:14px" novalidate>
      <label class="field"><span class="lbl">Current password</span><input type="password" name="current_password" autocomplete="current-password" required></label>
      <label class="field"><span class="lbl">New password</span><input type="password" name="new_password" autocomplete="new-password" required></label>
      <label class="field"><span class="lbl">Confirm new password</span><input type="password" name="confirm" autocomplete="new-password" required></label></form>`,
    actions: html`<button class="btn" data-close>Cancel</button><button class="btn primary" id="pw-save">Update password</button>`,
    onMount: (el, close) => {
      $("#pw-save", el).addEventListener("click", async (e) => {
        const f = $("#pw-form", el);
        const d = Object.fromEntries(new FormData(f));
        if (d.new_password !== d.confirm) return showFieldErrors(f, { confirm: "Passwords do not match." });
        busy(e.currentTarget);
        try {
          await api.post("/auth/change-password", { current_password: d.current_password, new_password: d.new_password });
          close(); toast("Password updated. Please sign in again on other devices.");
        } catch (err) { showFieldErrors(f, err.fieldErrors?.() || {}); errorToast(err); } finally { busy(e.currentTarget, false); }
      });
    },
  });
}

function setupSearch() {
  const input = $("#global-search"), box = $("#search-results");
  const hide = () => { box.hidden = true; };
  const run = debounce(async () => {
    const q = input.value.trim();
    if (q.length < 2) return hide();
    try {
      const r = await api.get("/dashboard/search", { q });
      const none = !r.tickets.length && !r.articles.length && !(r.people || []).length && !(r.tasks || []).length;
      mount(box, none ? html`<div class="muted small" style="padding:12px">No matches for “${q}”.</div>` : html`
        ${(r.people || []).length ? html`<div class="group-label">Employees — all their tickets</div>${r.people.map((m) => html`
          <a href="#/tickets?scope=all&requester=${encodeURIComponent(m.employee_code)}">${icon("user")}<span style="flex:1;min-width:0">${m.name} <span class="emp-id">${m.employee_code}</span></span><span class="muted small">${m.tickets} ticket${m.tickets === 1 ? "" : "s"}</span></a>`)}` : ""}
        ${r.tickets.length ? html`<div class="group-label">Tickets</div>${r.tickets.map((t) => html`
          <a href="#/tickets/${t.number}"><span class="t-id">${t.number}</span><span style="flex:1;min-width:0" class="t-subject">${t.subject}${t.requester ? html`<span class="t-sub2">${t.requester}${t.requester_code ? ` (${t.requester_code})` : ""}</span>` : ""}${matchLine(t.where, t.text, q)}</span><span class="muted small">${t.status}</span></a>`)}` : ""}
        ${(r.tasks || []).length ? html`<div class="group-label">Tasks</div>${r.tasks.map((t) => html`
          <a href="#/tasks/${t.number}"><span class="t-id">${t.number}</span><span style="flex:1;min-width:0" class="t-subject">${t.title}${matchLine(t.where, t.text, q)}</span><span class="muted small">${t.status}</span></a>`)}` : ""}
        ${r.articles.length ? html`<div class="group-label">Knowledge base</div>${r.articles.map((a) => html`
          <a href="#/kb/${a.id}">${icon("book")}<span>${a.title}</span></a>`)}` : ""}`);
      box.hidden = false;
    } catch { hide(); }
  }, 250);
  input.addEventListener("input", run);
  input.addEventListener("focus", () => { if (box.innerHTML && input.value.trim().length > 1) box.hidden = false; });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { hide(); input.blur(); }
    if (e.key === "Enter") { const a = $("a", box); if (a) { location.hash = a.getAttribute("href"); hide(); input.blur(); } }
  });
  box.addEventListener("click", (e) => { if (e.target.closest("a")) { hide(); input.value = ""; } });
  document.addEventListener("click", (e) => { if (!e.target.closest(".search")) hide(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { e.preventDefault(); input.focus(); }
  });
}

/** Which notifications this area shows: Task management → tasks only; IT desk → tickets only (people who use both). */
export function notifArea() {
  if ($("#shell")?.dataset.mode === "tasks") return "tasks";
  return switchable() ? "desk" : undefined;   // employees without the switch see everything in one list
}

function showUnread(count) {
  for (const id of ["bell-count", "nav-unread", "bn-unread", "nav-unread-t", "bn-unread-t"]) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.hidden = !count; el.textContent = count > 99 ? "99+" : count;
  }
}
export async function refreshUnread() {
  try { showUnread((await api.get("/notifications/unread-count", { area: notifArea() })).count); }
  catch { /* ignore */ }
}
// The bell is fed by the live-update check (every 10–30 s, see live.js) — no separate polling.
onUnread((u, chats) => {
  setChatCount(chats);
  const area = notifArea();
  showUnread(area === "tasks" ? u.tasks : area === "desk" ? u.desk : u.desk + u.tasks);
});
function pollUnread() {
  clearInterval(pollTimer);
  refreshUnread();
  startLive();
}

// ------------------------------------------------------------------ sign out after inactivity
// Any click, key press, scroll or touch counts as activity, in any open tab (shared through localStorage).
// Background polling does not. The server enforces the same limit when the browser was closed.
const ACT_KEY = "sd-last-active";
let idleTimer = null, lastWrite = 0;
const idleMs = () => Math.max(0, Number(brand.idle_timeout_minutes ?? 180)) * 60000;
function lastActive() { try { return Number(localStorage.getItem(ACT_KEY)) || 0; } catch { return 0; } }
function markActive(force = false) {
  const now = Date.now();
  if (!force && now - lastWrite < 15000) return;
  lastWrite = now;
  try { localStorage.setItem(ACT_KEY, String(now)); } catch { /* storage blocked */ }
}
function idleExpired() { const ms = idleMs(), last = lastActive(); return ms > 0 && last > 0 && Date.now() - last > ms; }
function idleMessage() {
  const m = idleMs() / 60000;
  const span = m % 60 === 0 ? `${m / 60} hour${m === 60 ? "" : "s"}` : `${m} minutes`;
  return `You were signed out after ${span} without activity. Please sign in again.`;
}
async function checkIdle() {
  if (!state.me || !idleExpired()) return;
  try { sessionStorage.setItem("sd-signed-out", idleMessage()); } catch { /* storage blocked */ }
  await signOut();
}
function startIdleWatch() {
  markActive(true);
  clearInterval(idleTimer);
  idleTimer = setInterval(checkIdle, 30000);
}
for (const ev of ["pointerdown", "keydown", "wheel", "touchstart", "scroll", "mousemove"]) {
  window.addEventListener(ev, () => { if (state.me && !idleExpired()) markActive(); }, { passive: true, capture: true });
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) checkIdle(); });
window.addEventListener("focus", checkIdle);

async function signOut() {
  // stop phone notifications for this person on this device (a shared phone must not show their updates)
  try { await api.logout(await pwa.endpointForSignOut()); } catch { /* ignore */ }
  clearInterval(pollTimer);
  clearInterval(idleTimer);
  stopLive();
  resetState();
  landed = false;
  navigate("/login");
  route();
}

// ------------------------------------------------------------------ router
async function route() {
  const { path, query } = parseHash();
  if (typeof cleanup === "function") { try { cleanup(); } catch { /* ignore */ } }
  cleanup = null;

  if (path === "/login") {
    if (state.me) return navigate("/");
    return loginPage.render($("#app"), { onLogin: boot });
  }
  if (!state.me) return navigate("/login");
  if (path === "/" && switchable() && prefersTasks() && !landed) { landed = true; return navigate("/tasks"); }
  landed = true;
  if (!$("#view")) renderShell();
  const mode = path.startsWith("/tasks") || (path === "/notifications" && query.area === "tasks") ? "tasks" : "desk";
  const modeChanged = $("#shell").dataset.mode !== mode;
  $("#shell").dataset.mode = mode;
  if (modeChanged) refreshUnread();   // the bell counts this area's notifications only
  $("#bell-link")?.setAttribute("href", mode === "tasks" ? "#/notifications?area=tasks" : "#/notifications");
  $$("[data-mode-go]").forEach((a) => a.classList.toggle("on", a.dataset.modeGo === mode));
  if (mode === "desk" && path === "/") { try { localStorage.setItem("sd-area", "desk"); } catch { /* */ } }

  // Each navigation renders into a fresh container, so a slow page that finishes loading after the
  // user has moved on writes into a detached element instead of over the current page.
  const host = $("#view");
  const view = document.createElement("div");
  view.className = "page";
  host.replaceChildren(view);
  for (const [re, fn, key, perm] of ROUTES) {
    const m = path.match(re);
    if (!m) continue;
    const navKey = key === "tasks-list" && path === "/tasks/list" ? `tasks-${query.preset || "ongoing"}` : key;
    $$(".nav a, .bottom-nav a").forEach((a) => a.classList.toggle("active", a.dataset.nav === navKey || (key === "tasks-list" && a.dataset.nav === "tasks-list")));
    $("#shell")?.classList.remove("nav-open", "search-open");
    if (perm && !can(perm)) {
      mount(view, html`<div class="card"><div class="empty">${icon("lock")}<h3>Not available</h3><p>You do not have access to this page.</p></div></div>`);
      return;
    }
    window.scrollTo(0, 0);
    try {
      const c = await fn(view, m.slice(1), query);
      if (view.isConnected) cleanup = c; else if (typeof c === "function") c();  // navigated away meanwhile
    } catch (e) { if (view.isConnected) errorToast(e); }
    if (view.isConnected) host.focus({ preventScroll: true });
    return;
  }
  mount(view, html`<div class="card"><div class="empty">${icon("alert")}<h3>Page not found</h3>
    <p><a href="#/">Back to dashboard</a></p></div></div>`);
}

async function boot() {
  try {
    // load the profile and the (rarely changing) catalog together: saves one round trip on most pages
    await Promise.all([loadMe(), catalog().catch(() => null)]);
    await refreshTaskAccess();
    startIdleWatch();
    pwa.resumePush();   // this device already allowed notifications: link it to whoever signed in
    setTimezone(state.me.timezone);
    $("#app").innerHTML = "";
    if (parseHash().path === "/login") navigate("/"); // hashchange triggers route()
    else route();
  } catch (e) { errorToast(e); }
}

setSessionLostHandler(() => {
  if (!state.me) return;
  clearInterval(idleTimer);
  stopLive();
  resetState();
  landed = false;
  toast("Your session has ended. Please sign in again.", "info");
  navigate("/login");
});

window.addEventListener("hashchange", route);
(async function start() {
  await loadBrand();
  pwa.registerServiceWorker(() => refreshUnread());   // phone app + notifications
  if (idleExpired()) {   // came back after the limit: end the old session before anything loads
    try { sessionStorage.setItem("sd-signed-out", idleMessage()); } catch { /* storage blocked */ }
    try { await api.logout(await pwa.endpointForSignOut()); } catch { /* ignore */ }
    try { localStorage.removeItem(ACT_KEY); } catch { /* storage blocked */ }
  }
  const ok = await refreshSession().catch(() => false);
  if (ok) await boot();
  else if (parseHash().path !== "/login") navigate("/login"); // hashchange triggers route()
  else route();
})();

export { esc };
