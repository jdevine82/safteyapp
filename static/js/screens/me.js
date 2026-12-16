import { api } from "../api.js";
import { idb } from "../idb.js";
import { applyPrefs, go, isSuper, layout, mount, route, setSession, state } from "../core.js";
import { esc, fmtDate, toast } from "../ui.js";
import { pending } from "../sync.js";

function b64ToUint8(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}

async function enablePush() {
  const key = state.session && state.session.vapid_public_key;
  if (!key) return toast("Push notifications aren't set up on the server yet.");
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return toast("This phone's browser can't do push. On iPhone, add the app to your home screen first.", 6000);
  const perm = await Notification.requestPermission();
  if (perm !== "granted") return toast("Notifications were not allowed.");
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToUint8(key) });
  await api("/api/auth/push-subscribe", { method: "POST", body: sub.toJSON() });
  toast("Notifications on");
}

route("/me", async () => {
  const me = state.me;
  const prefs = me.prefs || {};
  const q = await pending();
  const roleLabel = me.is_apprentice ? "Apprentice" : me.role[0].toUpperCase() + me.role.slice(1);
  mount(layout({ title: "Me", backTo: false, body: `
    <div class="card"><div class="title">${esc(me.name)}</div><div class="muted">${esc(me.email)} · ${roleLabel}</div></div>
    <div class="list">
      <a class="card link" href="#/me/notifications"><div class="title">Notifications</div></a>
      <a class="card link" href="#/take5-list/mine"><div class="title">My Take 5s</div></a>
      <a class="card link" href="#/actions/mine"><div class="title">My actions</div></a>
      <a class="card link" href="#/me/licences"><div class="title">My licences and tickets</div></a>
      ${isSuper() ? '<a class="card link" href="#/dashboard"><div class="title">Dashboard</div><div class="muted small">Jobs, overdue items, near misses and refreshers</div></a>' : ""}
      <a class="card link" href="#/me/competency"><div class="title">My competency sign-offs</div><div class="muted small">What I'm signed off on and when refreshers are due</div></a>
      ${isSuper() ? '<a class="card link" href="#/licences"><div class="title">Licence register</div><div class="muted small">Who holds what, and what is expiring</div></a>' : ""}
      ${isSuper() ? '<a class="card link" href="#/checkins"><div class="title">Lone-worker check-ins</div></a><a class="card link" href="#/take5-list/attention"><div class="title">Take 5s needing a supervisor</div></a>' : ""}
      ${q.length ? `<a class="card link amber" href="#/queue"><div class="title">${q.length} waiting to upload</div></a>` : ""}
    </div>
    <h3>Display</h3>
    <div class="f">Theme</div>
    <div class="seg">${["light", "dark", "auto"].map((t) => `<button data-theme="${t}" aria-pressed="${(prefs.theme || "light") === t}">${t[0].toUpperCase() + t.slice(1)}</button>`).join("")}</div>
    <label class="check"><input type="checkbox" id="big" ${prefs.large_buttons ? "checked" : ""}><span><span class="t">Larger buttons</span><span class="s">Easier with gloves</span></span></label>
    <button class="btn secondary block" id="push">Turn on notifications</button>
    <h3>Password</h3>
    <details class="card"><summary class="title">Change password</summary>
      <label class="f" for="cur">Current password</label><input id="cur" type="password" autocomplete="current-password">
      <label class="f" for="nw">New password (10+ characters)</label><input id="nw" type="password" autocomplete="new-password">
      <button class="btn block" id="chpw" style="margin-top:8px">Change password</button></details>
    <button class="btn danger block" id="out">Sign out</button>
    <p class="muted small">Lost your phone? Ask an admin to sign you out everywhere.</p>` }), (el) => {
    const savePrefs = async (p) => {
      try { const r = await api("/api/auth/prefs", { method: "POST", body: p }); state.me.prefs = r.prefs; applyPrefs(r.prefs); idb.set("kv", "me", state.me); }
      catch (e) { toast(e.message); }
    };
    el.querySelectorAll("[data-theme]").forEach((b) => b.onclick = async () => { await savePrefs({ theme: b.dataset.theme }); go("#/me"); });
    el.querySelector("#big").onchange = (e) => savePrefs({ large_buttons: e.target.checked });
    el.querySelector("#push").onclick = () => enablePush().catch((e) => toast(e.message));
    el.querySelector("#chpw").onclick = async () => {
      try { await api("/api/auth/change-password", { method: "POST", body: { current_password: el.querySelector("#cur").value, new_password: el.querySelector("#nw").value } }); toast("Password changed"); }
      catch (e) { toast(e.message); }
    };
    el.querySelector("#out").onclick = async () => {
      const left = await pending();
      if (left.length && !confirmOut.armed) { confirmOut.armed = true; toast(`${left.length} item(s) haven't uploaded yet. Tap Sign out again to sign out anyway.`, 6000); return; }
      await api("/api/auth/logout", { method: "POST" }).catch(() => {});
      await idb.clear("kv");
      setSession(null);
      go("#/login");
    };
  });
});
const confirmOut = { armed: false };

route("/me/notifications", async () => {
  const items = await api("/api/notifications");
  api("/api/notifications/read-all", { method: "POST" }).catch(() => {});
  mount(layout({ title: "Notifications", body: `<div class="list">${items.map((n) => `<a class="card link ${n.urgent ? "red" : ""}" href="${esc(n.url || "#/")}">
    <div class="title">${esc(n.title)}${n.read ? "" : ' <span class="badge">new</span>'}</div><div>${esc(n.body)}</div><div class="muted small">${fmtDate(n.at)}</div></a>`).join("") || '<div class="muted">No notifications.</div>'}</div>` }));
}, { online: true });
