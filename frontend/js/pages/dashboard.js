import { api } from "../api.js";
import { watch } from "../live.js";
import { state, can, catalog, supportGroups } from "../state.js";
import { $, html, mount, icon, fmtRelative, fmtMinutes, fmtNum, statusBadge, prioBadge, emptyState, errorToast,
  skeletonRows, toast } from "../ui.js";
import { trendChart, hbars, donut, tipHandlers } from "../charts.js";

export async function render(view, _params, query) {
  const ops = can("dashboard.ops");
  const mode = ops && query.view !== "mine" ? "ops" : "mine";
  if (mode === "ops") return renderOps(view);
  return renderEmployee(view, ops);
}

const greet = () => {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
};

function viewSwitch(active) {
  return html`<div class="seg" role="tablist">
    <button role="tab" class="${active === "ops" ? "on" : ""}" data-href="#/">Operations</button>
    <button role="tab" class="${active === "mine" ? "on" : ""}" data-href="#/?view=mine">My requests</button></div>`;
}
function wireSwitch(view) {
  view.querySelectorAll(".seg [data-href]").forEach((b) => b.addEventListener("click", () => { location.hash = b.dataset.href; }));
}

// ===================================================================== employee
async function renderEmployee(view, showSwitch) {
  const first = state.me.full_name.split(" ")[0];
  mount(view, html`
    ${showSwitch ? html`<div class="page-head" style="margin-bottom:16px"><div></div>${viewSwitch("mine")}</div>` : ""}
    <section class="hero live" id="hero">
      <span class="hero-blob b1" aria-hidden="true"></span><span class="hero-blob b2" aria-hidden="true"></span>
      <span class="hero-spot" aria-hidden="true"></span>
      <div>
        <div class="hero-kicker"><span class="live-dot"></span> IT Service Desk is online</div>
        <h1>${greet()}, ${first}</h1>
        <p>How can IT help you today? Search for a quick fix or raise a ticket.</p>
        <form class="search" id="kb-quick" role="search">${icon("search")}
          <input type="search" name="q" placeholder="Try: VPN disconnects" aria-label="Search the knowledge base"></form>
      </div>
      <a class="btn primary hero-cta" href="#/tickets/new">${icon("plus")} Raise a ticket</a>
    </section>
    <div class="home-stats" id="emp-kpis">${[1, 2, 3, 4].map(() => html`<div class="card hs-tile"><div class="skeleton" style="width:50%"></div><div class="skeleton" style="width:30%;height:26px;margin-top:10px"></div></div>`)}</div>
    <div class="card my-trend" style="margin-top:20px">
      <div class="card-head"><h2>${icon("chart")} My ticket trend</h2>
        <div class="seg sm" id="tr-period" role="tablist">
          <button role="tab" data-p="30d">30 days</button><button role="tab" data-p="6m" class="on">6 months</button><button role="tab" data-p="12m">12 months</button></div></div>
      <div class="card-body">
        <div class="tr-stats" id="tr-stats">${[1, 2, 3, 4].map(() => html`<div class="tr-stat"><div class="skeleton" style="width:60%"></div><div class="skeleton" style="width:40%;height:22px;margin-top:8px"></div></div>`)}</div>
        <div class="tr-grid">
          <div class="tr-main"><div class="legend"><span><i style="background:var(--chart-1)"></i>Raised</span><span><i style="background:var(--chart-2)"></i>Resolved</span></div>
            <div id="tr-chart"></div></div>
          <div class="tr-side"><h3>Where my tickets are now</h3><div id="tr-status"></div>
            <h3 style="margin-top:16px">What I raise most</h3><div id="tr-cat"></div></div>
        </div>
      </div>
    </div>
    <div class="grid grid-main-side" style="margin-top:20px">
      <div class="card"><div class="card-head"><h2>Recently updated</h2><a href="#/tickets?scope=mine" class="small">View all</a></div>
        <div class="card-body flush"><div class="table-wrap"><table class="data"><thead><tr><th>Ticket</th><th>Subject</th><th>Status</th><th class="hide-sm">Assigned to</th><th class="hide-sm">Updated</th></tr></thead>
        <tbody id="emp-recent">${skeletonRows(4, 5)}</tbody></table></div></div></div>
      <div class="stack">
        <div class="card"><div class="card-head"><h2>Popular answers</h2><a class="small" href="#/kb">Knowledge base</a></div>
          <ul class="list" id="pop" style="padding-bottom:6px"></ul></div>
      </div>
    </div>`);
  if (showSwitch) wireSwitch(view);
  $("#kb-quick", view).addEventListener("submit", (e) => {
    e.preventDefault();
    location.hash = `#/kb?q=${encodeURIComponent(e.target.q.value.trim())}`;
  });

  // ---- my ticket trend
  let period = "6m";
  const STATUS_COLORS = { "Waiting for you": "#f59e0b", "Being worked on": "#2563eb", Resolved: "#16a34a", Closed: "#64748b", Cancelled: "#cbd5e1" };
  const dur = (h) => h === null ? "—" : h < 1 ? html`${Math.max(1, Math.round(h * 60))}<small>min</small>`
    : h < 48 ? html`${Math.round(h)}<small>hrs</small>` : html`${Math.round(h / 24)}<small>days</small>`;
  async function loadTrend() {
    const d = await api.get("/dashboard/my-trend", { period });
    if (!$("#tr-chart", view)?.isConnected) return;
    const from = d.points[0]?.date || "";    // the first day the counts include
    const T = d.totals, span = { "30d": "in the last 30 days", "6m": "in the last 6 months", "12m": "in the last 12 months" }[period];
    mount($("#tr-stats", view), html`
      <a class="tr-stat link" href="#/tickets?scope=mine&date_from=${from}" title="Open the tickets you raised ${span}">
        <span>Raised ${icon("chevRight")}</span><b data-count="${T.raised}">${T.raised}</b><em>${span}</em></a>
      <a class="tr-stat link" href="#/tickets?scope=mine&resolved_from=${from}" title="Open your tickets resolved or closed ${span}">
        <span>Resolved ${icon("chevRight")}</span><b data-count="${T.resolved}">${T.resolved}</b><em>resolved or closed ${span}</em></a>
      <div class="tr-stat"><span>Average time to fix</span><b>${dur(T.avg_resolution_hours)}</b><em>from raising to resolved</em></div>
      <div class="tr-stat ${T.on_time_percent !== null && T.on_time_percent < 80 ? "warn" : "good"}"><span>Fixed on time</span>
        <b>${T.on_time_percent === null ? "—" : html`${T.on_time_percent}<small>%</small>`}</b><em>within the promised time</em></div>`);
    const axis = { day: (p) => p.label, week: (p) => p.label.replace("Week of ", ""), month: (p) => p.label.slice(0, 3) }[d.bucket];
    trendChart($("#tr-chart", view), d.points, { word: "raised", axis });
    const st = d.by_status.filter((s) => s.value);
    mount($("#tr-status", view), st.length ? html`<div class="tr-donut"><div id="tr-dn">${donut(st, STATUS_COLORS)}</div>
      <div class="stack" style="gap:7px;flex:1">${st.map((s) => html`<div class="tr-key"><i style="background:${STATUS_COLORS[s.label]}"></i>${s.label}<b>${s.value}</b></div>`)}</div></div>`
      : html`<p class="muted small">No tickets yet.</p>`);
    const dsvg = $("#tr-dn svg", view); if (dsvg) tipHandlers(dsvg);
    mount($("#tr-cat", view), hbars(d.by_category, { max: 5 }));
    countUp(view);
  }
  view.querySelectorAll("#tr-period [data-p]").forEach((b) => b.addEventListener("click", () => {
    period = b.dataset.p;
    view.querySelectorAll("#tr-period [data-p]").forEach((x) => x.classList.toggle("on", x === b));
    loadTrend().catch(errorToast);
  }));
  const stopHero = liveHero(view);

  const fill = async (quiet = false) => { try {
    const [d, kb] = await Promise.all([api.get("/dashboard/employee"), api.get("/kb/articles", { limit: 5 })]);
    if (!$("#emp-kpis", view)?.isConnected) return;
    const s = d.summary;
    mount($("#emp-kpis", view), html`
      ${homeStat("Open tickets", s.open, "#/tickets?scope=mine&status=open", "ticket", "blue", "not closed yet")}
      ${homeStat("Awaiting your reply", s.awaiting_me, "#/tickets?scope=mine&status=PENDING_EMPLOYEE", "send", s.awaiting_me ? "amber" : "slate", s.awaiting_me ? "IT is waiting for your answer" : "nothing needs your reply")}
      ${homeStat("Being worked on", s.in_progress, "#/tickets?scope=mine&status=ASSIGNED,IN_PROGRESS,REOPENED", "clock", "violet", "IT is working on these")}
      ${homeStat("Fixed — please confirm", s.resolved, "#/tickets?scope=mine&status=RESOLVED", "check", s.resolved ? "green" : "slate", s.resolved ? "check the fix and close it" : "nothing to confirm")}`);
    mount($("#emp-recent", view), d.recent.length ? html`${d.recent.map((t) => html`
      <tr class="clickable" data-href="#/tickets/${t.number}"><td><span class="t-id">${t.number}</span></td>
      <td><span class="t-subject">${t.subject}</span></td><td>${statusBadge(t.status)}</td>
      <td class="hide-sm">${t.assignee || html`<span class="muted">Not yet assigned</span>`}</td>
      <td class="hide-sm muted">${fmtRelative(t.updated_at)}</td></tr>`)}` :
      html`<tr><td colspan="5">${emptyState("No tickets yet", "When you raise a ticket it will appear here.", "inbox",
        html`<a class="btn primary sm" href="#/tickets/new">Raise your first ticket</a>`)}</td></tr>`);
    rowLinks(view);
    countUp(view);
    mount($("#pop", view), kb.length ? html`${kb.map((a) => html`<li><a class="item" href="#/kb/${a.id}">${a.title}
      <div class="t-sub2">${a.category || "General"}</div></a></li>`)}` : html`<li class="muted small">No articles yet.</li>`);
  } catch (e) { if (!quiet) errorToast(e); } };
  await Promise.all([fill(), loadTrend().catch(() => {})]);
  const live = watch({ tickets: true }, () => Promise.all([fill(true), loadTrend().catch(() => {})]));   // updates by itself
  return () => { live.stop(); stopHero(); };
}

const calm = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Numbers count up from 0 the first time they appear (KPI tiles, trend stats). */
function countUp(root) {
  root.querySelectorAll(".kpi .value, .tr-stat b[data-count]").forEach((el) => {
    if (el.dataset.counted) return;
    el.dataset.counted = "1";
    const target = Number(el.dataset.count ?? el.textContent);
    if (!Number.isFinite(target) || target <= 0 || calm() || el.children.length) return;
    const t0 = performance.now(), dur = Math.min(900, 300 + target * 40);
    const tick = (t) => {
      const k = Math.min(1, (t - t0) / dur);
      el.textContent = String(Math.round(target * (1 - Math.pow(1 - k, 3))));
      if (k < 1) requestAnimationFrame(tick);
    };
    el.textContent = "0";
    requestAnimationFrame(tick);
  });
}

/** Welcome banner: a soft light follows the mouse; the search box cycles through example problems. */
function liveHero(view) {
  const hero = $("#hero", view), input = $("#kb-quick input", view);
  if (!hero) return () => {};
  const move = (e) => {
    const r = hero.getBoundingClientRect();
    hero.style.setProperty("--mx", `${((e.clientX - r.left) / r.width) * 100}%`);
    hero.style.setProperty("--my", `${((e.clientY - r.top) / r.height) * 100}%`);
  };
  hero.addEventListener("pointermove", move);
  const examples = ["VPN disconnects", "printer offline", "ERP report mismatch", "new Bin code", "Outlook not syncing",
    "laptop running slow", "password reset", "Wi-Fi not connecting"];
  let i = 0;
  const timer = calm() ? null : setInterval(() => {
    if (document.activeElement === input || input.value) return;
    i = (i + 1) % examples.length;
    input.classList.add("ph-swap");
    setTimeout(() => { input.placeholder = `Try: ${examples[i]}`; input.classList.remove("ph-swap"); }, 220);
  }, 2800);
  return () => { clearInterval(timer); hero.removeEventListener("pointermove", move); };
}


/** Home page tiles (same look as the "My ticket trend" tiles). */
function homeStat(label, value, href, ic, tone, foot) {
  return html`<a class="card hs-tile ${tone}" href="${href}" title="Open: ${label}">
    <div class="hs-top"><span class="hs-ic">${icon(ic)}</span><span class="hs-lbl">${label}</span>${icon("chevRight")}</div>
    <b class="hs-num" data-count="${value ?? 0}">${value ?? "—"}</b><em class="hs-foot">${foot}</em></a>`;
}
function kpi(label, value, href, tone = "", foot = "") {
  return html`<div class="kpi ${tone}">${href ? html`<a class="kpi-link" href="${href}" aria-label="${label}"></a>` : ""}
    <div class="label">${label}</div><div class="value">${value ?? "—"}</div>${foot ? html`<div class="foot">${foot}</div>` : ""}</div>`;
}
function rowLinks(root) {
  root.querySelectorAll("tr[data-href]").forEach((tr) => {
    tr.addEventListener("click", () => { location.hash = tr.dataset.href; });
  });
}

// ===================================================================== operations
const RANGES = [["7", "Last 7 days"], ["14", "Last 14 days"], ["30", "Last 30 days"], ["90", "Last 90 days"]];
const filters = { days: "14", group_id: "", category_id: "", department_id: "", desk: "" };
const DESKS = [["it", "IT", "inbox", "Hardware, network, email, accounts"], ["erp", "ERP-IT", "layers", "ERP software, data, reports"]];

async function renderOps(view) {
  const [cat, groups, depts] = await Promise.all([catalog(), supportGroups(), api.get("/departments").catch(() => [])]);
  if (!filters.desk) filters.desk = state.me.desk || "it";
  mount(view, html`
    <div class="page-head">
      <div><h1>Service operations</h1><div class="sub">Live queue health and performance — tickets marked “Both” count in IT and ERP-IT.</div></div>
      <div class="row">${viewSwitch("ops")}
        ${can("report.export") ? html`<button class="btn" id="exp">${icon("download")} Export to Excel</button>` : ""}</div>
    </div>
    <div class="desk-cards" id="desk-cards">${DESKS.map(([v, name, ic, sub]) => html`<button class="desk-card ${filters.desk === v ? "on" : ""}" data-desk="${v}" role="tab" aria-selected="${filters.desk === v}">
      <span class="desk-ic">${icon(ic)}</span><span class="dc-txt"><b>${name}</b><span>${sub}</span></span><span class="dc-open" id="dc-${v}"></span></button>`)}</div>
    <div class="card" style="margin-bottom:4px"><div class="toolbar" style="border:0">
      ${icon("filter")}<span class="small muted" style="margin-right:4px">Filters</span>
      <select id="f-days" aria-label="Date range">${RANGES.map(([v, l]) => html`<option value="${v}" ${filters.days === v ? "selected" : ""}>${l}</option>`)}</select>
      <select id="f-group" aria-label="Support group"><option value="">All support groups</option>${groups.map((g) => html`<option value="${g.id}" ${String(filters.group_id) === String(g.id) ? "selected" : ""}>${g.name}</option>`)}</select>
      <select id="f-cat" aria-label="Category"><option value="">All categories</option>${cat.categories.map((c) => html`<option value="${c.id}" ${String(filters.category_id) === String(c.id) ? "selected" : ""}>${c.name}</option>`)}</select>
      <select id="f-dept" aria-label="Department"><option value="">All departments</option>${depts.map((d) => html`<option value="${d.id}" ${String(filters.department_id) === String(d.id) ? "selected" : ""}>${d.name}</option>`)}</select>
      <span class="spacer"></span><button class="btn ghost sm" id="f-refresh">${icon("refresh")} Refresh</button>
    </div></div>
    <div class="section-label">Today <span class="pill" id="today-date"></span></div>
    <div class="today-mod" id="today">${[1, 2, 3].map(() => html`<div class="card td-tile"><div class="skeleton" style="width:50%"></div><div class="skeleton" style="width:30%;height:34px;margin-top:10px"></div></div>`)}</div>
    <div class="section-label">Live now <span class="pill" id="live-at"></span><span class="spacer"></span>
      <span class="queue-line" id="queue-line"></span></div>
    <div class="kpis" id="live">${Array.from({ length: 6 }, () => html`<div class="kpi"><div class="skeleton" style="width:60%"></div><div class="skeleton" style="width:35%;height:26px;margin-top:8px"></div></div>`)}</div>
    <div class="section-label">Performance</div>
    <div class="kpis" id="hist"></div>
    <div class="grid" style="grid-template-columns:minmax(0,1.7fr) minmax(0,1fr);margin-top:20px" id="row1">
      <div class="card"><div class="card-head"><h2>Ticket trend</h2>
        <div class="legend"><span><i style="background:var(--chart-1)"></i>Created</span><span><i style="background:var(--chart-2)"></i>Resolved</span></div></div>
        <div class="card-body" id="trend"></div></div>
      <div class="card"><div class="card-head"><h2>Priority mix</h2><span class="hint">Created in period</span></div>
        <div class="card-body" id="prio"></div></div>
    </div>
    <div class="grid grid-3" style="margin-top:20px">
      <div class="card"><div class="card-head"><h2>By category</h2></div><div class="card-body" id="bycat"></div></div>
      <div class="card"><div class="card-head"><h2>By department</h2></div><div class="card-body" id="bydept"></div></div>
      <div class="card"><div class="card-head"><h2>Engineer workload</h2><span class="hint">Open now</span></div>
        <div class="card-body flush"><table class="data"><thead><tr><th>Engineer</th><th class="num">Open</th><th class="num">High</th></tr></thead>
        <tbody id="work"></tbody></table></div></div>
    </div>`);
  wireSwitch(view);

  const read = () => {
    filters.days = $("#f-days", view).value; filters.group_id = $("#f-group", view).value;
    filters.category_id = $("#f-cat", view).value; filters.department_id = $("#f-dept", view).value;
  };
  ["#f-days", "#f-group", "#f-cat", "#f-dept"].forEach((s) => $(s, view).addEventListener("change", () => { read(); load(view); }));
  view.querySelectorAll("[data-desk]").forEach((b) => b.addEventListener("click", () => {
    filters.desk = b.dataset.desk;
    view.querySelectorAll("[data-desk]").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b); });
    load(view);
  }));
  $("#f-refresh", view).addEventListener("click", () => load(view));
  $("#exp", view)?.addEventListener("click", async () => {
    try {
      await api.download("/tickets/export.xlsx", { group_id: filters.group_id, category_id: filters.category_id,
        department_id: filters.department_id, desk: filters.desk, date_from: isoDaysAgo(Number(filters.days) - 1) }, "tickets.xlsx");
      toast("Export downloaded.");
    } catch (e) { errorToast(e); }
  });
  await load(view);
  const live = watch({ tickets: true }, () => load(view, true));   // numbers update when tickets change
  return () => live.stop();
}

// ---- "Today" module: raised today vs resolved today
function delta(now, before, upIsGood) {
  const diff = now - before;
  if (!diff) return html`<span class="td-delta same">Same as yesterday by this time</span>`;
  const good = upIsGood ? diff > 0 : diff < 0;
  return html`<span class="td-delta ${good ? "good" : "bad"}">${diff > 0 ? "▲" : "▼"} ${Math.abs(diff)} ${diff > 0 ? "more" : "fewer"} than yesterday by this time</span>`;
}
function hourLabel(h) { return `${((h + 11) % 12) + 1}${h < 12 ? "am" : "pm"}`; }

function drawToday(view, T, q) {
  const box = $("#today", view);
  if (!box || !T) return;
  $("#today-date", view).textContent = new Date(`${T.date}T12:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "2-digit", month: "short" });
  const busy = T.hours.filter((x) => x.raised || x.resolved).map((x) => x.hour);
  const from = Math.min(8, ...busy), to = Math.max(20, T.now_hour, ...busy);
  const hrs = T.hours.slice(from, to + 1);
  const max = Math.max(1, ...hrs.map((x) => Math.max(x.raised, x.resolved)));
  const solvedPct = T.raised ? Math.round((T.raised_solved * 100) / T.raised) : 0;
  const list = (rows, kind) => rows.length ? html`<ul class="td-list">${rows.map((t) => html`<li><a href="#/tickets/${t.number}">
      <span class="t-id">${t.number}</span><span class="td-subj"><b>${t.subject}</b>
      <span>${kind === "raised" ? html`${t.requester}${t.requester_code ? html` <span class="emp-id">${t.requester_code}</span>` : ""}` : html`by ${t.assignee || "—"}`}</span></span>
      ${prioBadge(t.priority)}<span class="td-time">${new Date(t.at).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: true, timeZone: state.me.timezone })}</span></a></li>`)}</ul>`
    : html`<p class="muted small td-none">${kind === "raised" ? "No tickets raised yet today." : "Nothing resolved yet today."}</p>`;
  mount(box, html`
    <a class="card td-tile raised" href="${q("today=raised")}">
      <div class="td-top"><span class="td-ic">${icon("inbox")}</span><span class="td-lbl">Tickets raised today</span><span class="kpi-go">${icon("chevRight")}</span></div>
      <div class="td-num" data-count="${T.raised}">${fmtNum(T.raised)}</div>
      ${delta(T.raised, T.raised_yesterday, false)}
      <div class="td-meta"><span><b>${T.raised_still_open}</b> still open</span><span class="${T.raised_unassigned ? "warn" : ""}"><b>${T.raised_unassigned}</b> unassigned</span><span><b>${T.raised_solved}</b> already solved</span></div>
    </a>
    <a class="card td-tile resolved" href="${q("today=resolved")}">
      <div class="td-top"><span class="td-ic">${icon("check")}</span><span class="td-lbl">Tickets resolved today</span><span class="kpi-go">${icon("chevRight")}</span></div>
      <div class="td-num" data-count="${T.resolved}">${fmtNum(T.resolved)}</div>
      ${delta(T.resolved, T.resolved_yesterday, true)}
      <div class="td-bar" title="${T.raised_solved} of the ${T.raised} tickets raised today are solved"><i style="width:${solvedPct}%"></i></div>
      <div class="td-meta"><span><b>${solvedPct}%</b> of today's tickets solved</span><span><b>${T.closed}</b> closed today</span></div>
    </a>
    <div class="card td-tile td-hours">
      <div class="td-top"><span class="td-lbl">Hour by hour</span><span class="spacer"></span>
        <div class="legend"><span><i style="background:var(--chart-1)"></i>Raised</span><span><i style="background:var(--chart-2)"></i>Resolved</span></div></div>
      <div class="td-chart" role="img" aria-label="Tickets raised and resolved per hour today">${hrs.map((x) => html`
        <div class="td-col ${x.hour === T.now_hour ? "now" : ""} ${x.hour > T.now_hour ? "later" : ""}" title="${hourLabel(x.hour)}–${hourLabel((x.hour + 1) % 24)}: ${x.raised} raised, ${x.resolved} resolved">
          <div class="td-bars"><i class="r" style="height:${(x.raised / max) * 100}%"></i><i class="s" style="height:${(x.resolved / max) * 100}%"></i></div>
          <span>${x.hour % 2 === 0 ? hourLabel(x.hour) : ""}</span></div>`)}</div>
    </div>
    <div class="card td-wide"><div class="card-head"><h2>Raised today</h2><a class="hint" href="${q("today=raised")}">View all ${fmtNum(T.raised)} →</a></div>${list(T.latest_raised, "raised")}</div>
    <div class="card td-wide"><div class="card-head"><h2>Resolved today</h2><a class="hint" href="${q("today=resolved")}">View all ${fmtNum(T.resolved)} →</a></div>${list(T.latest_resolved, "resolved")}</div>`);
}

function isoDaysAgo(n) {
  const d = new Date(); d.setDate(d.getDate() - n);
  return d.toLocaleDateString("en-CA", { timeZone: state.me.timezone });
}

async function load(view, quiet = false) {
  let d;
  try {
    const base = { start: isoDaysAgo(Number(filters.days) - 1), group_id: filters.group_id,
      category_id: filters.category_id, department_id: filters.department_id };
    const other = DESKS.find(([v]) => v !== filters.desk)[0];
    let o;
    [d, o] = await Promise.all([api.get("/dashboard/ops", { ...base, desk: filters.desk }),
      api.get("/dashboard/ops", { ...base, desk: other }).catch(() => null)]);
    const set = (v, x) => { const el = $(`#dc-${v}`, view); if (el && x) el.innerHTML = `<b>${x.live.open}</b> open`; };
    set(filters.desk, d); set(other, o);
  } catch (e) { if (!quiet) errorToast(e); return; }
  if (!$("#live", view)?.isConnected) return; // navigated away while loading
  const L = d.live, H = d.historical;
  const q = (s) => `#/tickets?${s}&desk=${filters.desk}${filters.group_id ? `&group_id=${filters.group_id}` : ""}`;
  $("#live-at", view).textContent = `as of ${new Date(d.generated_at).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", timeZone: state.me.timezone })}`;
  mount($("#live", view), html`
    ${kpi("Open", fmtNum(L.open), q("status=open"))}
    ${kpi("New today", fmtNum(L.new_today), q("status=open&sort=created_desc"))}
    ${kpi("Unassigned", fmtNum(L.unassigned), q("status=open&assignee=unassigned"), L.unassigned ? "warn" : "")}
    ${kpi("High", fmtNum(L.high), q("status=open&priority=P1"), L.high ? "alert" : "", "P1 · open")}
    ${kpi("Due within 4h", fmtNum(L.approaching_sla), q("sla=at_risk&sort=due"), L.approaching_sla ? "warn" : "")}
    ${kpi("Overdue", fmtNum(L.overdue), q("sla=breached&status=open&sort=due"), L.overdue ? "alert" : "")}
`);
  mount($("#queue-line", view), html`
    <a href="${q("status=PENDING_EMPLOYEE")}">Pending employee <b>${fmtNum(L.pending_employee)}</b></a>
    <a href="${q("status=PENDING_APPROVAL")}">Pending approval <b>${fmtNum(L.pending_approval)}</b></a>
    <a href="${q("status=RESOLVED,CLOSED&sort=updated_desc")}">Resolved today <b>${fmtNum(L.resolved_today)}</b></a>`);
  mount($("#hist", view), html`
    ${kpi("Total tickets", fmtNum(H.total_all_time), q("scope=all"), "", "all time · since the first ticket")}
    ${kpi("Avg first response", fmtMinutes(H.avg_first_response_minutes), null, "", "business time")}
    ${kpi("Avg resolution", fmtMinutes(H.avg_resolution_minutes), null, "", "business time, net of pauses")}
    ${kpi("SLA compliance", H.sla_compliance_percent === null ? "—" : html`${H.sla_compliance_percent}<small>%</small>`,
      `#/sla?desk=${filters.desk}&days=${filters.days}`, `clickable-kpi ${H.sla_compliance_percent !== null && H.sla_compliance_percent < 80 ? "warn" : ""}`,
      html`${H.sla_measured} resolved tickets<span class="kpi-go">View ticket-wise details ${icon("chevRight")}</span>`)}
    ${kpi("Reopen rate", H.reopen_rate_percent === null ? "—" : html`${H.reopen_rate_percent}<small>%</small>`)}
    ${kpi("Satisfaction", H.csat_average === null ? "—" : html`${H.csat_average}<small>/ 5</small>`, null, "", `${H.csat_responses} ratings`)}`);

  drawToday(view, d.today, q);
  trendChart($("#trend", view), d.trend);
  const colors = { P1: "#d92d20", P2: "#ef8a17", P3: "#2f74d6" };
  mount($("#prio", view), d.by_priority.length ? html`<div class="row" style="gap:22px;align-items:center;flex-wrap:nowrap">
    <div id="donut">${donut(d.by_priority, colors)}</div>
    <div class="stack" style="gap:8px;flex:1">${d.by_priority.map((p) => html`<div class="row" style="justify-content:space-between">
      ${prioBadge(p.label)}<b style="font-variant-numeric:tabular-nums">${p.value}</b></div>`)}</div></div>` :
    html`<p class="muted small">No tickets in this period.</p>`);
  const dsvg = $("#donut svg", view); if (dsvg) tipHandlers(dsvg);
  mount($("#bycat", view), hbars(d.by_category));
  mount($("#bydept", view), hbars(d.by_department));
  mount($("#work", view), d.workload.length ? html`${d.workload.slice(0, 8).map((w) => html`<tr class="clickable" data-href="#/tickets?assignee=${w.user_id}&status=open&desk=${filters.desk}">
    <td>${w.name}</td><td class="num"><b>${w.open}</b></td><td class="num">${w.high ? html`<span style="color:var(--danger);font-weight:600">${w.high}</span>` : "0"}</td></tr>`)}` :
    html`<tr><td colspan="3" class="muted small" style="padding:18px">No open assigned tickets.</td></tr>`);
  rowLinks(view);
}
