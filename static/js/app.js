// Entry point: load screens (they register routes), then start.
import { api } from "./api.js";
import { idb } from "./idb.js";
import { flush } from "./sync.js";
import { applyPrefs, refreshCache, render, setSession, state, updateQueueCount } from "./core.js";
import "./screens/login.js";
import "./screens/home.js";
import "./screens/take5.js";
import "./screens/take5view.js";
import "./screens/jobs.js";
import "./screens/incidents.js";
import "./screens/actions.js";
import "./screens/me.js";
import "./screens/admin.js";
import "./screens/library_editor.js";
import "./screens/swms.js";
import "./screens/swms_job.js";
import "./screens/roof.js";
import "./screens/licences.js";
import "./screens/registers.js";
import "./screens/sogs.js";
import "./screens/competency.js";
import "./screens/forms.js";

async function boot() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  try { state.branding = await api("/api/branding"); idb.set("kv", "branding", state.branding); }
  catch (_) { state.branding = (await idb.get("kv", "branding")) || {}; }
  try {
    setSession(await api("/api/auth/me"));
  } catch (e) {
    if (e.status === 0) {
      // offline: use the cached user so the Take 5 still works
      const me = await idb.get("kv", "me");
      if (me) { state.me = me; state.session = { user: me, csrf: null, mfa_required: false }; applyPrefs(me.prefs); }
    }
  }
  await updateQueueCount();
  await render();
  if (state.me && state.online) { flush().then(updateQueueCount); refreshCache(); }
}

boot();
