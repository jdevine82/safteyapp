// App core: session state, routing, layout, bottom navigation, offline cache refresh.
import { api, setCsrf, isOnline } from "./api.js";
import { idb } from "./idb.js";
import { esc, icons, toast } from "./ui.js";
import { flush, pending } from "./sync.js";

export const state = { me: null, session: null, branding: null, online: isOnline(), queue: 0 };
const routes = [];
export function route(pattern, handler, opts = {}) { routes.push({ re: new RegExp("^" + pattern + "$"), handler, opts }); }
export const go = (hash) => { if (location.hash === hash) render(); else location.hash = hash; };
export const query = () => new URLSearchParams((location.hash.split("?")[1]) || "");
export const back = () => (history.length > 1 ? history.back() : go("#/"));


export function applyPrefs(prefs = {}) {
  document.documentElement.classList.toggle("dark", prefs.theme === "dark" ||
    (prefs.theme !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches && prefs.theme === "auto"));
  document.documentElement.classList.toggle("big", !!prefs.large_buttons);
}

export function setSession(s) {
  state.session = s;
  state.me = s ? s.user : null;
  setCsrf(s ? s.csrf : null);
  if (s && !s.mfa_required) idb.set("kv", "me", s.user);
  applyPrefs(state.me ? state.me.prefs : {});
}

export async function refreshCache() {
  if (!isOnline() || !state.me) return;
  try {
    const [lib, jobs, staff] = await Promise.all([api("/api/library"), api("/api/jobs/snapshot"), api("/api/users/staff")]);
    await idb.set("kv", "library", lib);
    await idb.set("kv", "jobs", jobs);
    await idb.set("kv", "staff", staff);
    await idb.set("kv", "cached_at", new Date().toISOString());
  } catch (e) { /* keep the old cache */ }
}

const isSuper = () => state.me && (state.me.role === "supervisor" || state.me.role === "admin");
export { isSuper };

export function layout({ title, backTo, step, steps, body, footer, nav = true, hero }) {
  const banners = [];
  if (!state.online) banners.push('<div class="banner offline">No signal. Take 5 still works and will upload later.</div>');
  if (state.queue) banners.push(`<div class="banner queue">${state.queue} waiting to upload. <a href="#/queue">View</a></div>`);
  const top = hero || (title ? `<header class="topbar">
      ${backTo !== false ? `<button class="iconbtn" aria-label="Back" data-back>${icons.back}</button>` : ""}
      <h1>${esc(title)}</h1>${step ? `<span class="step">Step ${step} of ${steps}</span>` : ""}</header>
      ${step ? `<div class="progress">${Array.from({ length: steps }, (_, i) => `<span class="${i < step ? "on" : ""}"></span>`).join("")}</div>` : ""}` : "");
  const tabs = nav && state.me ? navBar() : "";
  return `<div class="screen ${nav ? "" : "no-nav"}">${top}${banners.join("")}<main class="content">${body}</main>${footer ? `<div class="footer-actions">${footer}</div>` : ""}</div>${tabs}`;
}

function navBar() {
  const h = location.hash || "#/";
  const tab = (href, label, icon, match) => `<a href="${href}" class="${match.test(h) ? "on" : ""}">${icon}<span>${label}</span></a>`;
  return `<nav class="tabs" aria-label="Main"><div class="in">
    ${tab("#/", "Home", icons.home, /^#\/?$/)}
    ${tab("#/jobs", "Jobs", icons.jobs, /^#\/jobs?/)}
    ${tab("#/forms", "Forms", icons.forms, /^#\/(forms|take5|incident|actions)/)}
    ${tab("#/library", "Library", icons.library, /^#\/library/)}
    ${tab("#/me", "Me", icons.me, /^#\/me/)}
    ${state.me.role === "admin" ? tab("#/admin", "Admin", icons.admin, /^#\/admin/) : ""}
  </div></nav>`;
}

export function mount(html, after) {
  const app = document.getElementById("app");
  app.innerHTML = html;
  app.querySelectorAll("[data-back]").forEach((b) => b.addEventListener("click", back));
  window.scrollTo(0, 0);
  if (after) after(app);
}

export async function render() {
  const hash = location.hash || "#/";
  const path = hash.slice(1).split("?")[0] || "/";
  for (const r of routes) {
    const m = path.match(r.re);
    if (!m) continue;
    if (!r.opts.public && !state.me) return go("#/login");
    if (!r.opts.public && state.session && state.session.mfa_required) return go("#/mfa");
    if (r.opts.online && !state.online) {
      return mount(layout({ title: "Needs a connection", body: `<div class="card amber"><div class="title">This needs signal</div>
        <p>Only the Take 5 works offline. This screen will work when you have a connection.</p></div>
        <a class="btn block" href="#/take5/new">Start Take 5</a>` }));
    }
    try { await r.handler(...m.slice(1)); import("./checkinbar.js").then((x) => x.refreshCheckinBar(/^\/(job\/|checkins)/.test(path))); }
    catch (e) {
      if (e.status === 401 || e.status === 423) return;
      mount(layout({ title: "Problem", body: `<div class="card red"><div class="title">Couldn't load this</div><p>${esc(e.message)}</p></div>` }));
    }
    return;
  }
  go("#/");
}

export async function updateQueueCount() {
  state.queue = (await pending()).length;
  const b = document.querySelector(".banner.queue");
  if (b && !state.queue) b.remove();
}

window.addEventListener("hashchange", render);
window.addEventListener("online", () => { state.online = true; render(); refreshCache(); });
window.addEventListener("offline", () => { state.online = false; render(); });
window.addEventListener("b2b:queue", async () => { await updateQueueCount(); });
window.addEventListener("b2b:unauth", (e) => {
  if (String(e.detail).includes("Second factor")) return go("#/mfa");
  if (!location.hash.startsWith("#/login") && !location.hash.startsWith("#/set-password") && !location.hash.startsWith("#/guest/")) {
    state.me = null; state.session = null; go("#/login");
  }
});

