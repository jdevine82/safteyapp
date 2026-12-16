// Fetch wrapper: sends the CSRF header, turns errors into readable messages.
let csrf = null;
export function setCsrf(t) { csrf = t; }

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export function isOnline() { return navigator.onLine !== false; }

export async function api(path, { method = "GET", body, form, raw } = {}) {
  const headers = {};
  if (csrf && method !== "GET") headers["x-csrf-token"] = csrf;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers["content-type"] = "application/json"; payload = JSON.stringify(body); }
  let r;
  try {
    r = await fetch(path, { method, headers, body: payload, credentials: "same-origin" });
  } catch (e) {
    throw new ApiError(0, "No connection. Check your signal and try again.");
  }
  if (raw) {
    if (!r.ok) throw new ApiError(r.status, await errText(r));
    return r;
  }
  if (r.status === 401) {
    const msg = await errText(r);
    window.dispatchEvent(new CustomEvent("b2b:unauth", { detail: msg }));
    throw new ApiError(401, msg);
  }
  if (r.status === 423) {
    window.dispatchEvent(new CustomEvent("b2b:admin-locked"));
    throw new ApiError(423, await errText(r));
  }
  if (!r.ok) throw new ApiError(r.status, await errText(r));
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r;
}

async function errText(r) {
  try {
    const j = await r.json();
    if (typeof j.detail === "string") return j.detail;
    if (Array.isArray(j.detail)) return j.detail.map((d) => d.msg).join(". ");
  } catch (_) { /* not json */ }
  return r.status >= 500 ? "Something went wrong on the server. Try again." : `Error ${r.status}`;
}
