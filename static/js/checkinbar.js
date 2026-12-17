// Floating lone-worker check-in bar: countdown and "I am OK" on every screen while a timer runs.
import { api } from "./api.js";
import { idb } from "./idb.js";
import { state } from "./core.js";
import { getPosition, toast } from "./ui.js";

let ci = null, fetchedAt = 0, ticker = null, bar = null;

function el() {
  if (bar) return bar;
  bar = document.createElement("div");
  bar.id = "cibar";
  bar.setAttribute("role", "status");
  bar.className = "hidden";
  document.body.appendChild(bar);
  return bar;
}

const fmt = (ms) => {
  const neg = ms < 0, s = Math.floor(Math.abs(ms) / 1000);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const t = h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
  return neg ? `${t} overdue` : t;
};

function draw() {
  const b = el();
  const onJobPage = ci && ci.job_id && new RegExp(`^#/job/${ci.job_id}(\\?|$)`).test(location.hash);
  const inLogin = /^#\/(login|mfa|setup)/.test(location.hash || "");
  if (!ci || !state.me || onJobPage || inLogin) { b.className = "hidden"; document.body.classList.remove("has-cibar", "has-cibar-top"); return; }
  // screens without the tab bar (the Take 5 steps) have their buttons at the bottom: put the bar at the top
  const top = !!document.querySelector(".screen.no-nav");
  const left = new Date(ci.next_due_at) - Date.now();
  const late = left < 0 || ci.alert_state === "alerting", soon = !late && left < 5 * 60000;
  b.className = [late ? "late" : soon ? "soon" : "", top ? "top" : ""].join(" ").trim();
  document.body.classList.add("has-cibar");
  document.body.classList.toggle("has-cibar-top", top);
  if (!b.firstChild) {
    b.innerHTML = `<a class="ci-info"><span class="ci-label"></span><span class="ci-time"></span></a><button class="btn ci-ok"></button>`;
    b.querySelector(".ci-ok").onclick = async (e) => {
      const btn = e.currentTarget; btn.disabled = true; btn.dataset.busy = "1";
      try {
        const pos = await getPosition(5000);
        const r = await api(`/api/checkins/${ci.id}/ok`, { method: "POST", body: { lat: pos && pos.lat, lng: pos && pos.lng } });
        ci = { ...ci, ...r }; idb.set("kv", "checkin", ci); toast("Checked in");
      } catch (err) { toast(err.message, 5000); }
      delete btn.dataset.busy; btn.disabled = false; draw();
    };
  }
  b.querySelector(".ci-info").href = ci.job_id ? `#/job/${ci.job_id}` : "#/checkins";
  b.querySelector(".ci-label").textContent = late ? "Check-in missed. Tap I am OK" : `Next check-in${ci.job ? " · " + ci.job : ""}`;
  b.querySelector(".ci-time").textContent = fmt(left);
  const ok = b.querySelector(".ci-ok");
  ok.textContent = state.online ? "I am OK" : "No signal";
  if (!state.online) ok.disabled = true; else if (!ok.dataset.busy) ok.disabled = false;
}

// Called after each screen render and every 15 seconds. Re-reads the server every minute,
// so a timer started or stopped on another screen (or phone) shows up.
export async function refreshCheckinBar(force = false) {
  // not signed in, or signed in but still on the authenticator step: don't ask the server
  // (a 401 would send the app back to the sign-in screen and redraw it every second)
  if (!state.me || (state.session && state.session.mfa_required) || /^#\/(login|mfa|setup)/.test(location.hash || "")) {
    ci = null; fetchedAt = 0; draw(); return;
  }
  if (state.online && (force || Date.now() - fetchedAt > 60000)) {
    try { ci = await api("/api/checkins/mine"); fetchedAt = Date.now(); idb.set("kv", "checkin", ci); }
    catch (_) { /* keep what we had */ }
  } else if (!ci && !fetchedAt) {
    ci = (await idb.get("kv", "checkin")) || null;
  }
  draw();
  if (!ticker) ticker = setInterval(() => { draw(); if (ci && Date.now() - fetchedAt > 60000) refreshCheckinBar(); }, 1000);
}
