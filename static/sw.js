// Service worker: caches the app shell so the Take 5 opens with no signal, and shows push notifications.
const VERSION = "b2b-v14";
const SHELL = [
  "/", "/static/css/app.css", "/static/manifest.webmanifest", "/static/icons/icon-192.png",
  "/static/js/app.js", "/static/js/core.js", "/static/js/api.js", "/static/js/idb.js", "/static/js/ui.js", "/static/js/sync.js", "/static/js/checkinbar.js",
  "/static/js/screens/login.js", "/static/js/screens/home.js", "/static/js/screens/take5.js", "/static/js/screens/take5view.js",
  "/static/js/screens/jobs.js", "/static/js/screens/incidents.js", "/static/js/screens/actions.js", "/static/js/screens/me.js",
  "/static/js/screens/admin.js", "/static/js/screens/library_editor.js", "/static/js/screens/swms.js", "/static/js/screens/swms_job.js", "/static/js/screens/roof.js",
  "/static/js/screens/licences.js",
  "/static/js/screens/registers.js", "/static/js/screens/sogs.js", "/static/js/screens/competency.js", "/static/js/screens/forms.js",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET") return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/files/")) return; // data: always from the network
  if (url.origin === location.origin) {
    // app shell: network first (so updates arrive), cache when offline
    e.respondWith(fetch(e.request).then((r) => {
      const copy = r.clone();
      if (r.ok) caches.open(VERSION).then((c) => c.put(e.request, copy));
      return r;
    }).catch(() => caches.match(e.request).then((m) => m || caches.match("/"))));
  } else if (url.hostname.endsWith("googleapis.com") || url.hostname.endsWith("gstatic.com")) {
    e.respondWith(caches.match(e.request).then((m) => m || fetch(e.request).then((r) => {
      const copy = r.clone(); caches.open(VERSION).then((c) => c.put(e.request, copy)); return r;
    })));
  }
});

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data.json(); } catch (_) { d = { title: "Border to Border Safety", body: e.data && e.data.text() }; }
  e.waitUntil(self.registration.showNotification(d.title || "Border to Border Safety", {
    body: d.body || "", icon: "/static/icons/icon-192.png", badge: "/static/icons/icon-192.png",
    data: { url: d.url || "/" }, requireInteraction: !!d.urgent, tag: d.urgent ? undefined : "b2b",
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = e.notification.data && e.notification.data.url ? e.notification.data.url : "/";
  e.waitUntil(self.clients.matchAll({ type: "window" }).then((list) => {
    for (const c of list) if ("focus" in c) { c.navigate(url); return c.focus(); }
    return self.clients.openWindow(url);
  }));
});
