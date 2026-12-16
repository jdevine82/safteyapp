// Offline queue. Take 5s (and late control photos) are saved on the phone and uploaded
// when the app is open with a connection. We don't rely on background sync (poor on iPhone).
import { api, ApiError } from "./api.js";
import { idb } from "./idb.js";

let running = false;

export async function savePhoto(blob, meta = {}) {
  const { uuid } = await import("./ui.js");
  const id = uuid();
  await idb.set("blobs", id, { blob, taken_at: new Date().toISOString(), ...meta });
  return id;
}

export async function photoURL(id) {
  const rec = await idb.get("blobs", id);
  return rec ? URL.createObjectURL(rec.blob) : null;
}

async function uploadPhoto(id) {
  const rec = await idb.get("blobs", id);
  if (!rec) return; // already uploaded earlier
  const f = new FormData();
  f.append("file", rec.blob, "photo.jpg");
  f.append("id", id);
  f.append("kind", rec.kind || "photo");
  if (rec.taken_at) f.append("taken_at", rec.taken_at);
  if (rec.lat != null) { f.append("lat", rec.lat); f.append("lng", rec.lng); }
  await api("/api/uploads/photo", { method: "POST", form: f });
}

export async function queue(entry) {
  await idb.set("outbox", entry.id, { ...entry, queued_at: new Date().toISOString(), error: null });
  notify();
}

export async function pending() {
  return (await idb.all("outbox")) || [];
}

function notify() { window.dispatchEvent(new CustomEvent("b2b:queue")); }

// Upload everything waiting. Returns {sent, failed}.
export async function flush() {
  if (running || navigator.onLine === false) return { sent: 0, failed: 0 };
  running = true;
  let sent = 0, failed = 0;
  try {
    for (const e of await pending()) {
      try {
        for (const pid of e.photos || []) await uploadPhoto(pid);
        if (e.kind === "take5") await api("/api/take5", { method: "POST", body: e.payload });
        else if (e.kind === "control-photo") await api(`/api/take5/${e.take5_id}/control-photo`, { method: "POST", body: e.payload });
        await idb.del("outbox", e.id);
        for (const pid of e.photos || []) await idb.del("blobs", pid);
        sent++;
      } catch (err) {
        failed++;
        if (err instanceof ApiError && err.status === 0) break; // lost signal: stop and try later
        if (err instanceof ApiError && err.status === 401) break; // signed out: try after login
        await idb.set("outbox", e.id, { ...e, error: err.message, tries: (e.tries || 0) + 1 });
      }
    }
  } finally {
    running = false;
    notify();
  }
  return { sent, failed };
}

window.addEventListener("online", () => flush());
