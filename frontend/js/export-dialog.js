// "Download Excel" with dates: pick a date range (Today, This month, … or your own From / To), by raised date
// or resolved date, and either every ticket in those dates or only what the list shows now.
// People without "Export reports" get their own tickets only (the server enforces it too).
import { api } from "./api.js";
import { $, $$, html, openModal, icon, toast, errorToast, debounce } from "./ui.js";
import { can } from "./state.js";

const pad = (n) => String(n).padStart(2, "0");
const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const show = (s) => (s ? new Date(`${s}T12:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "");

function presets() {
  const t = new Date(); t.setHours(12, 0, 0, 0);
  const day = (n) => { const d = new Date(t); d.setDate(d.getDate() + n); return d; };
  const monday = day(-((t.getDay() + 6) % 7));
  const m0 = new Date(t.getFullYear(), t.getMonth(), 1, 12);
  const lm0 = new Date(t.getFullYear(), t.getMonth() - 1, 1, 12), lm1 = new Date(t.getFullYear(), t.getMonth(), 0, 12);
  const fy = t.getMonth() >= 3 ? t.getFullYear() : t.getFullYear() - 1;      // Indian financial year (Apr–Mar)
  return [
    ["today", "Today", iso(t), iso(t)],
    ["yesterday", "Yesterday", iso(day(-1)), iso(day(-1))],
    ["week", "This week", iso(monday), iso(t)],
    ["month", "This month", iso(m0), iso(t)],
    ["lastmonth", "Last month", iso(lm0), iso(lm1)],
    ["3m", "Last 3 months", iso(day(-89)), iso(t)],
    ["fy", `This financial year (Apr ${fy})`, iso(new Date(fy, 3, 1, 12)), iso(t)],
    ["all", "All dates", "", ""],
    ["custom", "Custom dates…", null, null],
  ];
}

/**
 * @param {object} listFilters  the filters the ticket list is using now (without page)
 */
export function exportDialog(listFilters) {
  const own = !can("report.export");
  const P = presets();
  let pick = "month", from = P[3][2], to = P[3][3], basis = "raised", which = "all";
  const m = openModal({
    title: own ? "Download my tickets" : "Export tickets to Excel",
    subtitle: own ? "An Excel file of the tickets you raised, for the dates you choose." : "A formatted Excel file of the tickets in the dates you choose.",
    body: html`<div class="exp-dlg">
      <div class="field"><label>Dates</label>
        <div class="exp-presets">${P.map(([k, l]) => html`<button type="button" class="chip-btn ${k === pick ? "on" : ""}" data-p="${k}">${l}</button>`)}</div></div>
      <div class="exp-range">
        <div class="field"><label for="exp-from">From</label><input type="date" id="exp-from" value="${from}" max="${iso(new Date())}"></div>
        <div class="field"><label for="exp-to">To</label><input type="date" id="exp-to" value="${to}" max="${iso(new Date())}"></div>
      </div>
      <div class="field"><label>Date of</label>
        <div class="seg" id="exp-basis"><button type="button" class="on" data-b="raised">Raised (created)</button><button type="button" data-b="resolved">Resolved / closed</button></div></div>
      <div class="field"><label>Which tickets</label>
        <label class="exp-radio"><input type="radio" name="exp-which" value="all" checked> ${own ? "All my tickets in these dates (any status)" : "All tickets in these dates (any status)"}</label>
        <label class="exp-radio"><input type="radio" name="exp-which" value="list"> Only tickets matching the list on screen (tab, status, search, filters)</label></div>
      <div class="exp-sum" id="exp-sum" aria-live="polite">${icon("info")} <span>Counting…</span></div>
    </div>`,
    actions: html`<button class="btn" data-close>Cancel</button>
      <button class="btn primary" id="exp-go">${icon("download")} Download Excel</button>`,
  });
  const el = m.el;

  const params = () => {
    const base = which === "list" ? { ...listFilters } : {
      scope: own ? "mine" : (listFilters.scope === "mine" ? "mine" : "all"),
      ...(listFilters.desk ? { desk: listFilters.desk } : {}),
    };
    ["page", "today", "date_from", "date_to", "resolved_from", "resolved_to"].forEach((k) => delete base[k]);
    if (which === "all") delete base.status;
    if (from) base[basis === "raised" ? "date_from" : "resolved_from"] = from;
    if (to) base[basis === "raised" ? "date_to" : "resolved_to"] = to;
    if (own) { base.scope = "mine"; delete base.requester; }
    return Object.fromEntries(Object.entries(base).filter(([, v]) => v !== undefined && v !== null && v !== ""));
  };
  const valid = () => !(from && to && from > to);

  const count = debounce(async () => {
    const sum = $("#exp-sum", el), go = $("#exp-go", el);
    if (!valid()) {
      sum.className = "exp-sum bad"; sum.innerHTML = "";
      sum.append(document.createTextNode("“From” must be on or before “To”."));
      go.disabled = true; return;
    }
    go.disabled = false;
    try {
      const r = await api.get("/tickets", { ...params(), page_size: 1 });
      const when = from || to ? `${basis === "raised" ? "raised" : "resolved or closed"} ${from === to ? `on ${show(from)}` : `${from ? `from ${show(from)}` : ""}${to ? ` to ${show(to)}` : ""}`}` : "for all dates";
      sum.className = `exp-sum ${r.total ? "" : "warn"}`;
      sum.innerHTML = "";
      const b = document.createElement("b"); b.textContent = `${r.total.toLocaleString("en-IN")} ticket${r.total === 1 ? "" : "s"}`;
      sum.append(b, document.createTextNode(` ${when}${r.total > 10000 ? " — the first 10,000 will be downloaded" : ""}.`));
      go.disabled = !r.total;
    } catch { sum.className = "exp-sum"; sum.textContent = "Couldn't count the tickets — you can still download."; }
  }, 250);

  const setPreset = (k) => {
    pick = k;
    $$("[data-p]", el).forEach((b) => b.classList.toggle("on", b.dataset.p === k));
    const p = P.find((x) => x[0] === k);
    if (p && p[2] !== null) { from = p[2]; to = p[3]; $("#exp-from", el).value = from; $("#exp-to", el).value = to; }
    if (k === "custom") $("#exp-from", el).focus();
    count();
  };
  $$("[data-p]", el).forEach((b) => b.addEventListener("click", () => setPreset(b.dataset.p)));
  ["#exp-from", "#exp-to"].forEach((s) => $(s, el).addEventListener("change", () => {
    from = $("#exp-from", el).value; to = $("#exp-to", el).value;
    pick = "custom"; $$("[data-p]", el).forEach((b) => b.classList.toggle("on", b.dataset.p === "custom"));
    count();
  }));
  $$("[data-b]", el).forEach((b) => b.addEventListener("click", () => {
    basis = b.dataset.b; $$("[data-b]", el).forEach((x) => x.classList.toggle("on", x === b)); count();
  }));
  $$("[name=exp-which]", el).forEach((r) => r.addEventListener("change", () => { which = r.value; count(); }));
  $("#exp-go", el).addEventListener("click", async (e) => {
    const b = e.currentTarget;
    if (!valid()) return;
    b.disabled = true;
    try {
      await api.download("/tickets/export.xlsx", params(), "tickets.xlsx");
      toast("Excel file downloaded."); m.close();
    } catch (ex) { errorToast(ex); b.disabled = false; }
  });
  count();
}
