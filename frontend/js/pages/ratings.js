// ⭐ Satisfaction ratings — Dashboard → Satisfaction: which employee rated which ticket, the stars and their note.
// Same tickets as the dashboard's Satisfaction number (raised in the period, same IT department / filters).
import { api } from "../api.js";
import { state } from "../state.js";
import { $, $$, html, mount, icon, fmtDate, emptyState, errorToast, skeletonRows, deskBadge, empId } from "../ui.js";

const RANGES = [["7", "Last 7 days"], ["14", "Last 14 days"], ["30", "Last 30 days"], ["90", "Last 90 days"], ["365", "Last 12 months"]];
const DESKS = [["all", "IT + ERP-IT"], ["it", "IT"], ["erp", "ERP-IT"]];
const STARS = [["", "All ratings"], ["5", "★★★★★ 5"], ["4", "★★★★ 4"], ["3", "★★★ 3"], ["2", "★★ 2 or less"]];
const isoDaysAgo = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return d.toISOString().slice(0, 10); };
const stars = (n) => html`<span class="rt-stars" aria-label="${n} out of 5"><b>${"★".repeat(n)}</b><i>${"★".repeat(5 - n)}</i></span>`;

export async function render(view, _p, query = {}) {
  const f = {
    days: RANGES.some(([v]) => v === query.days) ? query.days : "14",
    desk: ["all", "it", "erp"].includes(query.desk) ? query.desk : (state.me.desk || "all"),
    rating: query.rating || "",
    group_id: query.group_id || "", category_id: query.category_id || "", department_id: query.department_id || "",
  };
  mount(view, html`
    <div class="crumbs"><a href="#/">Dashboard</a> / <span>Satisfaction</span></div>
    <div class="page-head"><div><h1>Satisfaction ratings</h1>
      <div class="sub">Every rating employees gave after their ticket was resolved — who rated which ticket, the stars and their note.</div></div></div>
    <div class="card" style="margin-bottom:16px"><div class="toolbar" style="border:0">
      ${icon("filter")}
      <select id="r-days" aria-label="Period">${RANGES.map(([v, l]) => html`<option value="${v}" ${f.days === v ? "selected" : ""}>${l}</option>`)}</select>
      <select id="r-desk" aria-label="IT department">${DESKS.map(([v, l]) => html`<option value="${v}" ${f.desk === v ? "selected" : ""}>${l}</option>`)}</select>
      <span class="spacer"></span><span class="small muted">Tickets raised in the period</span>
    </div></div>
    <div class="rt-sum" id="r-sum"></div>
    <div class="card"><div class="table-wrap"><table class="data rt-table">
      <thead><tr><th>Employee</th><th>Ticket</th><th>Rating</th><th>Note from the employee</th><th class="hide-sm">Assigned to</th><th class="hide-sm">Rated on</th></tr></thead>
      <tbody id="r-rows">${skeletonRows(6, 6)}</tbody></table></div></div>`);

  const push = () => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(f)) if (v) q.set(k, v);
    if (view.isConnected) history.replaceState(null, "", `#/ratings?${q}`);
  };

  async function load() {
    push();
    mount($("#r-rows", view), skeletonRows(6, 6));
    try {
      const d = await api.get("/dashboard/ratings", {
        start: isoDaysAgo(Number(f.days) - 1), desk: f.desk === "all" ? "all" : f.desk, ...(f.rating ? { rating: f.rating } : {}),
        ...(f.group_id ? { group_id: f.group_id } : {}), ...(f.category_id ? { category_id: f.category_id } : {}),
        ...(f.department_id ? { department_id: f.department_id } : {}),
      });
      const max = Math.max(1, ...Object.values(d.distribution));
      mount($("#r-sum", view), html`
        <div class="card rt-avg"><span class="lbl">Average rating</span>
          <b>${d.average ?? "—"}<small>/ 5</small></b>${d.average ? stars(Math.round(d.average)) : ""}
          <span class="muted small">${d.count} rating${d.count === 1 ? "" : "s"}</span></div>
        <div class="card rt-dist">${["5", "4", "3", "2", "1"].map((k) => html`
          <button class="rt-bar ${f.rating === k || (f.rating === "2" && k === "1") ? "on" : ""}" data-r="${k === "1" ? "2" : k}" title="Show ${k}-star ratings">
            <span>${k} ★</span><span class="track"><i style="width:${(d.distribution[k] / max) * 100}%"></i></span><b>${d.distribution[k]}</b></button>`)}</div>
        <div class="card rt-chips">${STARS.map(([v, l]) => html`<button class="chip-btn ${f.rating === v ? "on" : ""}" data-r="${v}">${l}</button>`)}</div>`);
      $$("[data-r]", view).forEach((b) => b.addEventListener("click", () => { f.rating = f.rating === b.dataset.r ? "" : b.dataset.r; load(); }));
      mount($("#r-rows", view), d.items.length ? d.items.map((i) => html`
        <tr class="clickable" data-href="#/tickets/${i.number}" tabindex="0">
          <td><b>${i.employee.name}</b>${empId(i.employee.code)}${i.employee.company ? html`<div class="small muted">${i.employee.company}</div>` : ""}</td>
          <td><span class="t-id">${i.number}</span> ${deskBadge(i.desk)}<div class="small rt-subj" title="${i.subject}">${i.subject}</div></td>
          <td class="rt-cell ${i.rating <= 2 ? "low" : i.rating >= 4 ? "high" : ""}">${stars(i.rating)}<span class="small muted">${i.rating}/5</span></td>
          <td class="rt-note">${i.comment ? html`“${i.comment}”` : html`<span class="muted small">No note</span>`}</td>
          <td class="hide-sm">${i.assignee || html`<span class="muted">—</span>`}</td>
          <td class="hide-sm small">${fmtDate(i.rated_at)}</td></tr>`)
        : html`<tr><td colspan="6">${emptyState(f.rating ? "No ratings with these stars" : "No ratings in this period",
            "Employees can rate a ticket once it is resolved.", "star")}</td></tr>`);
      $$("tr[data-href]", view).forEach((tr) => {
        tr.addEventListener("click", () => { location.hash = tr.dataset.href; });
        tr.addEventListener("keydown", (e) => { if (e.key === "Enter") location.hash = tr.dataset.href; });
      });
    } catch (e) { errorToast(e); mount($("#r-rows", view), html`<tr><td colspan="6">${emptyState("Couldn't load ratings", e.message, "alert")}</td></tr>`); }
  }
  $("#r-days", view).addEventListener("change", (e) => { f.days = e.target.value; load(); });
  $("#r-desk", view).addEventListener("change", (e) => { f.desk = e.target.value; load(); });
  load();
}
