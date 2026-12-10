import { api } from "../api.js";
import { state, catalog } from "../state.js";
import { $, $$, html, mount, icon, debounce, busy, toast, errorToast, showFieldErrors, prioBadge, fileSize, empId } from "../ui.js";
import { readClipboardFiles, onPasteFiles } from "../paste.js";

// Text put into the description when this subcategory is picked ("<category code>|<subcategory name, lower case>")
const SUB_TEMPLATES = {
  "BIN_CODE|create new bin": "Location Description - \nLocation Code - \nBin Code/ Asset Code - ",
};

const IS_MD = () => !!state.me?.roles?.includes("top_management");   // the Managing Director's tickets are private
const ALLOWED = ".png,.jpg,.jpeg,.gif,.webp,.bmp,.tif,.tiff,.heic,.heif,.pdf,.xlsx,.xls,.csv,.docx,.doc,.pptx,.ppt";

// Pre-filled starting points for the "Quick help" tiles on the home page (#/tickets/new?quick=…)
const QUICK_TEMPLATES = {
  password: {
    cat: "PASSWORD", type: "service_request", label: "Forgot password", urgency: 2,
    subject: "Password reset / account unlock",
    description: "System (Windows / Email / ERP / other): \nWhat happens when I try to sign in: \n"
  },
  outlook: {
    cat: "EMAIL", label: "Email / Outlook", urgency: 2, subject: "Outlook problem: ",
    description: "What is wrong (not syncing / cannot send / password prompt / other): \nSince when: \nError message (if any): \n"
  },
  printer: {
    cat: "PRINTER", label: "Printer / scanner", subject: "Printer not working: ",
    description: "Printer name or location: \nWhat happens (not printing / jammed / poor quality / offline): \n"
  },
  internet: {
    cat: "NETWORK", label: "Internet / VPN", urgency: 2, subject: "Internet / VPN problem: ",
    description: "Where are you working (office / home / site): \nWhat happens (slow / no connection / VPN drops): \nSince when: \n"
  },
  erp: {
    cat: "ERP_APP", label: "ERP problem", urgency: 2, subject: "ERP: ",
    description: "Screen / module: \nWhat I was trying to do: \nWhat happened instead (copy the error text): \n"
  },
  laptop: {
    cat: "HARDWARE", label: "Laptop / desktop", subject: "Laptop / desktop: ",
    description: "Device / asset tag: \nWhat is wrong (slow / not starting / broken part / need new device): \n"
  },
};

const DESKS = [
  ["it", "IT", "Computers, laptops, printers, network, email, accounts", "inbox"],
  ["erp", "ERP-IT", "ERP software: errors, data, reports, access", "layers"],
  ["both", "Both / not sure", "Involves both, or you're not sure", "users"],
];

export async function render(view, _params = [], query = {}) {
  const cat = await catalog();
  const MAX_MB = cat.max_upload_mb || 10;
  const me = state.me;
  const files = [];
  const idemKey = crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random();
  // Employees only choose urgency; impact is fixed at "Medium" so urgency High → P1, Medium → P2, Low → P3.
  const impact = 2;
  let urgency = 3;

  mount(view, html`
    <div class="crumbs"><a href="#/tickets">Tickets</a> / <span>New</span></div>
    <div class="page-head"><div><h1>Raise a ticket</h1>
      <div class="sub">Raising as <b>${me.full_name}</b>${empId(me.employee_code)}${me.department ? html` · ${me.department}` : ""}${me.location ? html` · ${me.location}` : ""}</div></div></div>
    <div class="new-ticket-wrap">
      <form class="card" id="tf" novalidate>
        <div class="card-body" style="padding:22px 24px">
          <div id="quick-note"></div>
          <section class="form-section">
            <div class="fieldset-title">Which IT department do you need?<span class="req">*</span></div>
            <div class="fieldset-sub">Choose first — the category list then shows only what that department handles.</div>
            <div class="desk-pick" id="desk-pick" role="radiogroup" aria-label="IT department">
              ${DESKS.map(([v, name, sub, ic]) => html`<div class="desk-opt" role="radio" tabindex="0" aria-checked="false" data-v="${v}">
                <span class="desk-ic">${icon(ic)}</span><span><b>${name}</b><span>${sub}</span></span></div>`)}
            </div>
            <div class="form-grid" style="margin-top:16px">
              <label class="field"><span class="lbl">Category<span class="req">*</span></span>
                <select name="category_id" required disabled><option value="">Choose the IT department first</option></select>
                <div class="help" id="cat-help"></div></label>
              <label class="field" id="sub-wrap"><span class="lbl">Subcategory <span class="muted" style="font-weight:400">(optional)</span></span>
                <select name="subcategory_id" disabled><option value="">—</option></select></label>
              <label class="field" id="custom-wrap" hidden><span class="lbl">Type your category<span class="req">*</span></span>
                <input type="text" name="custom_category" maxlength="80" placeholder="e.g. Biometric attendance machine, CCTV, Vendor portal">
                <div class="help">No category fits? Describe it in a few words — IT will sort it.</div></label>
            </div>
          </section>

          <section class="form-section">
            <div class="fieldset-title">Describe the issue</div>
            <div class="fieldset-sub">A clear subject and the exact error text help us fix it faster.</div>
            <div class="stack" style="gap:16px">
              ${IS_MD() ? html`<label class="field"><span class="lbl">IT administrator who will handle this<span class="req">*</span></span>
                <select name="assign_to_id" id="md-admin" required><option value="">Loading…</option></select>
                <span class="hint">${icon("lock")} Private: only you and the administrator you choose can see this ticket.</span></label>` : ""}
              <label class="field"><span class="lbl">Subject<span class="req">*</span></span>
                <input type="text" name="subject" maxlength="200" required placeholder="e.g. Purchase order approval screen shows an error"></label>
              <div id="dupes"></div>
              <label class="field"><span class="lbl">Description<span class="req">*</span></span>
                <textarea name="description" rows="5" maxlength="8000" required placeholder="What happened? When did it start? Who else is affected?"></textarea>
                <div class="help"><span id="desc-count">0</span> / 8000</div></label>
              <div class="field"><span class="lbl">Screenshots or PDF <span class="muted" style="font-weight:400">(optional)</span></span>
                <div class="drop-row"><div class="dropzone" id="drop" tabindex="0" role="button">${icon("clip")} Drop files here or <u>browse</u> · up to ${MAX_MB} MB each · images, PDF, Excel, CSV, Word, PowerPoint</div>
                  <button type="button" class="btn paste-btn" id="paste" title="Paste a screenshot or copied image (or press Ctrl+V)">${icon("clipboard")} Paste</button></div>
                <div class="help">Tip: take a screenshot (Win + Shift + S) and press <b>Ctrl + V</b> anywhere on this page.</div>
                <input type="file" id="file" multiple accept="image/*,${ALLOWED}" hidden>
                <div id="file-list"></div></div>
            </div>
          </section>

          <section class="form-section">
            <div class="fieldset-title">How urgent is it?</div>
            <div class="field" style="margin-top:10px"><span class="lbl">Urgency — how soon is it needed?</span><div class="choice-grid" id="urgency">
              ${[1, 2, 3].map((i) => html`<div class="choice ${i === 3 ? "on" : ""}" role="radio" tabindex="0" aria-checked="${i === 3}" data-v="${i}">
                <b>${["High", "Medium", "Low"][i - 1]}</b><span>${cat.urgency[i].split("— ")[1]}</span></div>`)}</div></div>
          </section>

          <section class="form-section">
            <div class="fieldset-title">Related ticket <span class="muted" style="font-weight:400">(optional)</span></div>
            <div class="form-grid" style="margin-top:12px">
              <label class="field"><span class="lbl">Earlier ticket number about the same problem</span><input type="text" name="related_ticket_number" placeholder="IT-26-000123"></label>
            </div>
          </section>
        </div>
        <div class="modal-foot" style="justify-content:space-between;align-items:center">
          <span class="small muted">Your name, department and location are added automatically.</span>
          <div class="row"><a class="btn" href="#/tickets">Cancel</a><button class="btn primary" type="submit">${icon("send")} Submit ticket</button></div>
        </div>
      </form>

    </div>`);

  const form = $("#tf", view);
  if (IS_MD()) {
    api.get("/it-admins").then((list) => {
      const sel = $("#md-admin", view);
      if (!sel) return;
      sel.innerHTML = "";
      sel.append(new Option("Choose an IT administrator…", ""));
      for (const u of list) sel.append(new Option(`${u.full_name}${u.job_title ? " — " + u.job_title : ""}`, u.id));
    }).catch(errorToast);
  }
  let desk = "";

  const setSeg = (seg, v) => $$("button", seg).forEach((b) => b.classList.toggle("on", b.dataset.v === v));
  // ---- 1. IT department first, then categories of that department
  function pickDesk(v) {
    desk = v;
    $$("#desk-pick .desk-opt", view).forEach((o) => { const on = o.dataset.v === v; o.classList.toggle("on", on); o.setAttribute("aria-checked", on); });
    const list = cat.categories.filter((c) => !c.is_other && (v === "both" || c.desk === v));
    const keep = form.category_id.value;
    mount(form.category_id, html`<option value="">Select a category…</option>${list.map((c) => html`<option value="${c.id}">${c.name}</option>`)}
      <option value="__other">Other — type your own…</option>`);
    form.category_id.disabled = false;
    if (list.some((c) => String(c.id) === keep)) form.category_id.value = keep;
    form.category_id.dispatchEvent(new Event("change"));
    showFieldErrors(form, {});
  }
  $("#desk-pick", view).addEventListener("click", (e) => { const o = e.target.closest(".desk-opt"); if (o) pickDesk(o.dataset.v); });
  $("#desk-pick", view).addEventListener("keydown", (e) => {
    const o = e.target.closest(".desk-opt"); if (o && (e.key === " " || e.key === "Enter")) { e.preventDefault(); pickDesk(o.dataset.v); }
  });

  form.category_id.addEventListener("change", () => {
    const other = form.category_id.value === "__other";
    $("#custom-wrap", view).hidden = !other;
    $("#sub-wrap", view).hidden = other;
    if (other) setTimeout(() => form.custom_category.focus(), 0);
    const c = cat.categories.find((x) => String(x.id) === form.category_id.value);
    const sub = form.subcategory_id;
    mount(sub, html`<option value="">${c?.subcategories.length ? "Select…" : "—"}</option>${(c?.subcategories || []).map((s) => html`<option value="${s.id}">${s.name}</option>`)}`);
    sub.disabled = !c?.subcategories.length;
    $("#cat-help", view).textContent = c?.requires_approval ? "This request type needs approval before work starts." : (c?.description || "");
    checkDupes();
  });

  function wireChoices(id, set) {
    const box = $(id, view);
    const pick = (el) => { $$(".choice", box).forEach((c) => { c.classList.toggle("on", c === el); c.setAttribute("aria-checked", c === el); }); set(Number(el.dataset.v)); };
    box.addEventListener("click", (e) => { const c = e.target.closest(".choice"); if (c) pick(c); });
    box.addEventListener("keydown", (e) => { const c = e.target.closest(".choice"); if (c && (e.key === " " || e.key === "Enter")) { e.preventDefault(); pick(c); } });
  }
  wireChoices("#urgency", (v) => { urgency = v; });


  // ---- description templates for some subcategories (filled in when the description is still empty)
  const subTemplate = () => {
    const c = cat.categories.find((x) => String(x.id) === form.category_id.value);
    const s = c?.subcategories.find((x) => String(x.id) === form.subcategory_id.value);
    return (c && s && SUB_TEMPLATES[`${c.code}|${s.name.trim().toLowerCase()}`]) || "";
  };
  let lastTemplate = "";
  const applyTemplate = () => {
    const t = subTemplate(), cur = form.description.value;
    if (!cur.trim() || cur === lastTemplate) {          // never overwrite what the user typed
      form.description.value = t;
      $("#desc-count", view).textContent = t.length;
      if (t) {   // cursor at the end of the first line, ready to type
        const end = t.indexOf("\n") > 0 ? t.indexOf("\n") : t.length;
        form.description.focus(); form.description.setSelectionRange(end, end);
      }
    }
    lastTemplate = t;
  };
  form.subcategory_id.addEventListener("change", applyTemplate);
  form.category_id.addEventListener("change", applyTemplate);

  form.description.addEventListener("input", () => { $("#desc-count", view).textContent = form.description.value.length; });

  const checkDupes = debounce(async () => {
    const subject = form.subject.value.trim();
    const box = $("#dupes", view);
    if (subject.length < 6) { box.innerHTML = ""; return; }
    try {
      const cid = Number(form.category_id.value) || null;
      const d = await api.post("/tickets/duplicate-check", { subject, category_id: cid });
      mount(box, d.length ? html`<div class="notice warn">${icon("alert")}<div><b>You may already have a ticket for this</b>
        ${d.map((x) => html`<div><a href="#/tickets/${x.number}" target="_blank" rel="noopener">${x.number}</a> — ${x.subject} <span class="muted">(${x.status})</span></div>`)}
        <div class="small muted" style="margin-top:4px">Add a comment there instead of raising a new ticket, if it's the same issue.</div></div></div>` : "");
    } catch { box.innerHTML = ""; }
  }, 500);

  form.subject.addEventListener("input", () => { checkDupes(); });

  // ---- quick-help template from the home page
  const tpl = QUICK_TEMPLATES[query.quick];
  if (tpl) {
    const c = cat.categories.find((x) => x.code === tpl.cat);
    if (c) { pickDesk(c.desk); form.category_id.value = String(c.id); form.category_id.dispatchEvent(new Event("change")); }
    form.subject.value = tpl.subject; form.description.value = tpl.description;
    $("#desc-count", view).textContent = form.description.value.length;
    if (tpl.urgency) $(`#urgency .choice[data-v="${tpl.urgency}"]`, view)?.click();
    mount($("#quick-note", view), html`<div class="notice" style="margin-bottom:16px">${icon("zap")}<div><b>Started from “${tpl.label}”</b>
      Fill in the blanks below — change anything you like.</div></div>`);
    setTimeout(() => { form.subject.focus(); form.subject.setSelectionRange(form.subject.value.length, form.subject.value.length); }, 50);
  }

  // ---- attachments (uploaded after the ticket is created)
  const drop = $("#drop", view), input = $("#file", view);
  const renderFiles = () => mount($("#file-list", view), html`${files.map((f, i) => html`<div class="attach"><span class="ic">${icon("file")}</span>
    <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis">${f.name}</span><span class="muted small">${fileSize(f.size)}</span>
    <button type="button" class="btn ghost sm" data-rm="${i}" aria-label="Remove ${f.name}">${icon("x")}</button></div>`)}`);
  const addFiles = (list) => {
    for (const f of list) {
      const ext = "." + f.name.split(".").pop().toLowerCase();
      if (!ALLOWED.split(",").includes(ext)) { toast(`${f.name}: only images, PDF, Excel, CSV, Word and PowerPoint files can be attached`, "err"); continue; }
      if (f.size > MAX_MB * 1048576) { toast(`${f.name}: larger than ${MAX_MB} MB`, "err"); continue; }
      if (files.length >= 5) { toast("Attach up to 5 files here; add more from the ticket page.", "info"); break; }
      files.push(f);
    }
    renderFiles();
  };
  drop.addEventListener("click", () => input.click());
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
  input.addEventListener("change", () => { addFiles(input.files); input.value = ""; });
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("drag"); }));
  drop.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));
  $("#paste", view).addEventListener("click", async () => {
    try { const got = await readClipboardFiles(); addFiles(got); toast(`${got.length} pasted image${got.length > 1 ? "s" : ""} added.`); }
    catch (ex) { toast(ex.message, "info"); }
  });
  onPasteFiles(view, (got) => { addFiles(got); toast(`${got.length} pasted file${got.length > 1 ? "s" : ""} added.`); });
  $("#file-list", view).addEventListener("click", (e) => { const b = e.target.closest("[data-rm]"); if (b) { files.splice(Number(b.dataset.rm), 1); renderFiles(); } });

  // ---- submit
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(form));
    const errs = {};
    if (!desk) { toast("First choose the IT department: IT, ERP-IT or Both.", "err"); $("#desk-pick", view).scrollIntoView({ behavior: "smooth", block: "center" }); return; }
    const other = v.category_id === "__other";
    if (!v.category_id) errs.category_id = "Choose a category — or “Other — type your own” at the bottom of the list.";
    if (other && (v.custom_category || "").trim().length < 3) errs.custom_category = "Type the category in a few words (at least 3 characters).";
    if (IS_MD() && !v.assign_to_id) errs.assign_to_id = "Choose the IT administrator who should handle this ticket.";
    if ((v.subject || "").trim().length < 5) errs.subject = "Subject must be at least 5 characters.";
    if ((v.description || "").trim().length < 10) errs.description = "Please describe the issue (at least 10 characters).";
    else if (lastTemplate && v.description.replace(/\s+/g, " ").trim() === lastTemplate.replace(/\s+/g, " ").trim())
      errs.description = "Fill in the details after each “-” (e.g. the location and bin code).";
    if (v.related_ticket_number && !/^[A-Za-z]{2,5}-\d{2,4}-\d{6}$/.test(v.related_ticket_number.trim())) errs.related_ticket_number = "Use a ticket number like IT-26-000123 or ERP-26-000045.";
    if (Object.keys(errs).length) return showFieldErrors(form, errs);
    showFieldErrors(form, {});

    const c = cat.categories.find((x) => String(x.id) === v.category_id);
    const body = {
      subject: v.subject.trim(), description: v.description.trim(),
      category_id: other ? null : Number(v.category_id),
      custom_category: other ? v.custom_category.trim() : null,
      subcategory_id: !other && v.subcategory_id ? Number(v.subcategory_id) : null, desk,
      impact, urgency, contact_method: "portal",
      related_ticket_number: v.related_ticket_number?.trim() || null,
      ...(IS_MD() ? { assign_to_id: Number(v.assign_to_id) } : {}),
    };
    const btn = $("button[type=submit]", form);
    busy(btn);
    try {
      const t = await api.post("/tickets", body, { headers: { "Idempotency-Key": idemKey } });
      let failed = 0;
      for (const f of files) {
        try { await api.uploadFile(`/tickets/${t.number}/attachments`, f); } catch { failed++; }
      }
      confirmation(view, t, failed);
    } catch (ex) {
      showFieldErrors(form, ex.fieldErrors?.() || {});
      errorToast(ex);
    } finally { busy(btn, false); }
  });
}

function confirmation(view, t, failed) {
  mount(view, html`<div class="card" style="max-width:640px;margin:20px auto">
    <div class="confirm-hero"><div class="ok-ring">${icon("check")}</div>
      <h1>Ticket submitted</h1><div class="num">${t.number}</div>
      <p class="muted">We've routed it to <b>${t.support_group?.name || "the Service Desk"}</b>${t.assignee ? html` and assigned it to <b>${t.assignee.full_name}</b>` : ""}.</p>
    </div>
    <div class="card-body" style="padding:0 28px 26px">
      <dl class="kv"><dt>Subject</dt><dd>${t.subject}</dd><dt>Category</dt><dd>${t.category.name}</dd>
      <dt>Priority</dt><dd>${prioBadge(t.priority)}</dd></dl>
      ${failed ? html`<div class="notice warn" style="margin-top:16px">${icon("alert")}<div>${failed} attachment(s) could not be uploaded. You can add them from the ticket page.</div></div>` : ""}
      <div class="row" style="margin-top:22px;justify-content:center">
        <a class="btn primary" href="#/tickets/${t.number}">View ticket</a><a class="btn" href="#/tickets/new" id="another">Raise another</a></div>
    </div></div>`);
  $("#another", view).addEventListener("click", (e) => { e.preventDefault(); render(view); history.replaceState(null, "", "#/tickets/new"); });

}
