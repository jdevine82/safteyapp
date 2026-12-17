// Small UI helpers: escaping, toasts, dates, photos, GPS and a finger signature pad.
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export function toast(msg, ms = 3000) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), ms);
}

export function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

const TZ = "Australia/Sydney";
// Unambiguous dates, e.g. "16 Dec 2026, 8:30 am"
export function fmtDate(iso, withTime = true) {
  if (!iso) return "-";
  const d = new Date(iso);
  const o = { day: "numeric", month: "short", year: "numeric", timeZone: TZ };
  if (withTime) Object.assign(o, { hour: "numeric", minute: "2-digit" });
  return d.toLocaleString("en-AU", o);
}
export function fmtTime(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString("en-AU", { hour: "numeric", minute: "2-digit", timeZone: TZ });
}

export const icons = {
  back: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>',
  home: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 11l9-7 9 7v9H3z"/></svg>',
  jobs: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V4h8v3"/></svg>',
  forms: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M6 3h9l4 4v14H6z"/><path d="M9 12h6M9 16h6"/></svg>',
  library: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 4h6v16H4zM14 4h6v16h-6z"/></svg>',
  me: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21c1-4 4-6 8-6s7 2 8 6"/></svg>',
  admin: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2"/></svg>',
  camera: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/></svg>',
  phone: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M5 3h4l2 5-3 2a11 11 0 006 6l2-3 5 2v4a2 2 0 01-2 2A17 17 0 013 5a2 2 0 012-2z"/></svg>',
};

// GPS with a short timeout; never blocks the form if refused or slow.
export function getPosition(timeout = 8000) {
  return new Promise((resolve) => {
    if (!navigator.geolocation) return resolve(null);
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude, accuracy: p.coords.accuracy }),
      () => resolve(null), { enableHighAccuracy: true, timeout, maximumAge: 60000 });
  });
}

// Shrink a camera photo on the phone before upload (saves data on weak signal).
export async function compressImage(file, maxEdge = 1600, quality = 0.8) {
  let bmp;
  try { bmp = await createImageBitmap(file, { imageOrientation: "from-image" }); }
  catch (_) { bmp = await new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = URL.createObjectURL(file); }); }
  const w = bmp.width, h = bmp.height;
  const scale = Math.min(1, maxEdge / Math.max(w, h));
  const c = document.createElement("canvas");
  c.width = Math.round(w * scale); c.height = Math.round(h * scale);
  c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
  return new Promise((res) => c.toBlob((b) => res(b || file), "image/jpeg", quality));
}

// Opens the camera directly. Evidence photos use capture so they come from the camera, not the gallery.
export function pickPhoto({ evidence = false, gallery = false } = {}) {
  return new Promise((resolve) => {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = "image/*";
    if (!gallery) inp.setAttribute("capture", "environment"); // gallery: screenshots and saved photos allowed
    inp.onchange = () => resolve(inp.files && inp.files[0] ? inp.files[0] : null);
    inp.click();
  });
}

export function signaturePad(canvas) {
  const ctx = canvas.getContext("2d");
  let drawing = false, dirty = false, last = null;
  function size() {
    const r = canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    canvas.width = r.width * ratio; canvas.height = r.height * ratio;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.lineWidth = 2.5; ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#111";
    ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, r.width, r.height);
    dirty = false;
  }
  const pos = (e) => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  canvas.addEventListener("pointerdown", (e) => { drawing = true; last = pos(e); canvas.setPointerCapture(e.pointerId); });
  canvas.addEventListener("pointermove", (e) => {
    if (!drawing) return;
    const p = pos(e);
    ctx.beginPath(); ctx.moveTo(last.x, last.y); ctx.lineTo(p.x, p.y); ctx.stroke();
    last = p; dirty = true;
  });
  const up = () => { drawing = false; };
  canvas.addEventListener("pointerup", up);
  canvas.addEventListener("pointercancel", up);
  requestAnimationFrame(size);
  return { clear: size, isEmpty: () => !dirty, toDataURL: () => canvas.toDataURL("image/png") };
}

export function riskChip(level) {
  const cls = { low: "green", medium: "amber", high: "red" }[level] || "";
  return `<span class="chip ${cls}">Risk ${esc(level || "-")}</span>`;
}

export function statusChip(status) {
  const m = {
    submitted: ["green", "Done"], closed: ["green", "Closed"], awaiting_supervisor: ["red", "Waiting for supervisor"],
    part_complete: ["amber", "Photo still needed"], open: ["amber", "Open"], investigating: ["amber", "Investigating"],
    done: ["green", "Done"], needed: ["amber", "Take 5 needed"], needs_signature: ["amber", "Needs signature"], draft: ["amber", "Draft"], awaiting: ["red", "Waiting for supervisor"], part: ["amber", "Photo still needed"],
    flagged: ["amber", "Problem reported"], requested: ["amber", "Waiting to be issued"], active: ["blue", "Permit active"],
    expired: ["red", "Permit expired"], cancelled: ["", "Cancelled"], missing: ["amber", "Not done"],
  };
  const [cls, label] = m[status] || ["", status];
  return `<span class="chip ${cls}">${esc(label)}</span>`;
}

// Take a photo with the camera and upload it straight away (online-only screens). Returns the file id.
export async function takeAndUpload({ evidence = true, gallery = false } = {}) {
  const f = await pickPhoto({ evidence, gallery });
  if (!f) return null;
  const blob = await compressImage(f);
  const pos = await getPosition(5000);
  const id = uuid();
  const fd = new FormData();
  fd.append("file", blob, "photo.jpg");
  fd.append("id", id);
  fd.append("kind", evidence ? "evidence" : "photo");
  fd.append("taken_at", new Date().toISOString());
  if (pos) { fd.append("lat", pos.lat); fd.append("lng", pos.lng); }
  const { api } = await import("./api.js");
  await api("/api/uploads/photo", { method: "POST", form: fd });
  return id;
}

// ---- 5 x 5 risk matrix (mirrors app/services/risk.py)
export const BANDS = ["low", "medium", "high", "extreme"];
export function band(l, c, m) {
  const s = l * c, b = m.bands;
  return s <= b.low_max ? "low" : s <= b.medium_max ? "medium" : s <= b.high_max ? "high" : "extreme";
}
export function justifiedAfter(l, c, controls, effects) {
  const red = { likelihood: 0, consequence: 0 }, soft = { likelihood: 0, consequence: 0 };
  for (const k of controls) {
    if (k.custom || !k.control_id) continue;
    const eff = k.effect || "likelihood";
    if (!(eff in red)) continue;
    const n = Number(effects[k.level] || 0);
    if (k.level === "administrative" || k.level === "ppe") soft[eff] += n; else red[eff] += n;
  }
  const cap = Number(effects.admin_ppe_cap ?? 1);
  return [Math.max(1, l - red.likelihood - Math.min(cap, soft.likelihood)),
          Math.max(1, c - red.consequence - Math.min(cap, soft.consequence))];
}
export function bandChip(b, prefix = "") {
  const cls = { low: "green", medium: "amber", high: "red", extreme: "red extreme" }[b] || "";
  return `<span class="chip ${cls}">${esc(prefix)}${esc(b ? b[0].toUpperCase() + b.slice(1) : "-")}</span>`;
}

// Job list chip: SWMS status when the job has a SWMS, otherwise Take 5 status.
export function jobChip(j) {
  if (j.stop_work) return '<span class="chip red">Stop work</span>';
  const sw = j.swms;
  if (sw && sw.has_swms) return sw.ready ? '<span class="chip green">SWMS signed</span>' : '<span class="chip amber">SWMS to sign</span>';
  if (j.needs && j.needs.swms_required) return '<span class="chip red">No SWMS</span>';
  return statusChip(j.take5 ? j.take5.code : "needed");
}
