// API client. The access token lives only in memory; the refresh token is an HttpOnly cookie
// the browser sends to /api/v1/auth only. Every call carries X-Requested-With as an anti-CSRF signal.
const BASE = "/api/v1";
let accessToken = null;
let refreshing = null;
let onSessionLost = () => {};

export class ApiError extends Error {
  constructor(status, body) {
    const e = (body && body.error) || {};
    super(e.message || `Request failed (${status})`);
    this.status = status;
    this.code = e.code || "error";
    this.details = e.details || [];
    this.requestId = e.request_id;
  }
  fieldErrors() {
    const out = {};
    for (const d of this.details) if (d.field) out[d.field.replace(/^erp\./, "erp_")] = d.message || this.message;
    return out;
  }
}

// Device IDs are no longer used: forget any ID an older version stored in this browser
try { localStorage.removeItem("sd-device-id"); } catch { /* storage blocked */ }

const CHUNK = 3 * 1024 * 1024;   // same as the server's piece size

export function setSessionLostHandler(fn) { onSessionLost = fn; }
export function hasToken() { return !!accessToken; }

async function doRefresh() {
  const r = await fetch(`${BASE}/auth/refresh`, {
    method: "POST", credentials: "same-origin", headers: { "X-Requested-With": "fetch" },
  });
  if (!r.ok) {
    accessToken = null;
    const b = await r.json().catch(() => null);
    if (b && b.error && b.error.code === "session_idle") {   // the login page explains why
      try { sessionStorage.setItem("sd-signed-out", b.error.message); } catch { /* storage blocked */ }
    }
    return false;
  }
  accessToken = (await r.json()).access_token;
  return true;
}

export function refreshSession() {
  if (!refreshing) refreshing = doRefresh().finally(() => { refreshing = null; });
  return refreshing;
}

export async function request(method, path, { body, query, headers = {}, raw = false, form } = {}, retry = true) {
  let url = BASE + path;
  if (query) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") q.set(k, v);
    const s = q.toString();
    if (s) url += (url.includes("?") ? "&" : "?") + s;
  }
  const h = { "X-Requested-With": "fetch", ...headers };
  if (accessToken) h.Authorization = `Bearer ${accessToken}`;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { h["Content-Type"] = "application/json"; payload = JSON.stringify(body); }

  const r = await fetch(url, { method, headers: h, body: payload, credentials: "same-origin" });
  if (r.status === 401 && retry && !path.startsWith("/auth/login")) {
    if (await refreshSession()) return request(method, path, { body, query, headers, raw, form }, false);
    onSessionLost();
  }
  if (raw) {
    if (!r.ok) throw new ApiError(r.status, await r.json().catch(() => null));
    return r;
  }
  if (r.status === 204) return null;
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new ApiError(r.status, data);
  return data;
}

export const api = {
  get: (p, query) => request("GET", p, { query }),
  post: (p, body, opts = {}) => request("POST", p, { body, ...opts }),
  put: (p, body) => request("PUT", p, { body }),
  patch: (p, body) => request("PATCH", p, { body }),
  del: (p) => request("DELETE", p),
  upload: (p, form) => request("POST", p, { form }),
  async login(email, password) {
    const data = await request("POST", "/auth/login", { body: { email, password } }, false);
    accessToken = data.access_token;
    return data;
  },
  async logout(pushEndpoint = null) {
    try { await request("POST", "/auth/logout", pushEndpoint ? { body: { push_endpoint: pushEndpoint } } : {}, false); }
    finally { accessToken = null; }
  },
  /** Attach one file. Files over 3 MB go up in 3 MB pieces (the host refuses requests over 4.5 MB). */
  async uploadFile(path, file, fields = {}) {
    const fd = new FormData();
    for (const [k, v] of Object.entries(fields)) fd.append(k, v);
    if (file.size <= CHUNK) { fd.append("file", file); return request("POST", path, { form: fd }); }
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
    for (let i = 0, n = 0; i < file.size; i += CHUNK, n++) {
      const part = new FormData();
      part.append("upload_id", id); part.append("index", String(n)); part.append("part", file.slice(i, i + CHUNK), "part");
      await request("POST", "/uploads/chunk", { form: part });
    }
    fd.append("upload_id", id); fd.append("filename", file.name);
    return request("POST", path, { form: fd });
  },
  /** Fetch a protected file (sign-in required) as a Blob, 3 MB at a time (responses over 4.5 MB are refused). */
  async blob(path, query) {
    const first = await request("GET", path, { query, raw: true, headers: { Range: `bytes=0-${CHUNK - 1}` } });
    const type = first.headers.get("content-type") || "";
    const range = /\/(\d+)$/.exec(first.headers.get("content-range") || "");
    if (first.status !== 206 || !range) return first.blob();
    const total = Number(range[1]);
    const parts = [await first.blob()];
    let got = parts[0].size;
    while (got < total) {
      const r = await request("GET", path, { query, raw: true, headers: { Range: `bytes=${got}-${got + CHUNK - 1}` } });
      const b = await r.blob();
      if (!b.size) throw new Error("The download was interrupted. Please try again.");
      parts.push(b); got += b.size;
    }
    return new Blob(parts, { type });
  },
  async download(path, query, fallbackName) {
    const r = await request("GET", path, { query, raw: true });
    const blob = await r.blob();
    const cd = r.headers.get("content-disposition") || "";
    const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
    const name = m ? decodeURIComponent(m[1]) : fallbackName;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  },
};
