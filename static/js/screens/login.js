import { api } from "../api.js";
import { go, layout, mount, refreshCache, route, setSession, state } from "../core.js";
import { esc, toast } from "../ui.js";
import { flush } from "../sync.js";

function brandHero() {
  const b = state.branding || {};
  return `<div class="hero" style="text-align:center;padding-top:calc(40px + env(safe-area-inset-top));padding-bottom:30px">
    ${b.logo ? `<img class="logo" style="height:64px" src="${esc(b.logo)}" alt="${esc(b.business_name)}">` : `<div class="brand" style="font-size:26px">${esc(b.business_name || "Border to Border")}</div>`}
    <div class="tagline" style="font-size:18px;margin-top:6px">${esc(b.tagline || "We make it happen")}</div>
    <div style="margin-top:8px;font-weight:600">Safety</div></div>`;
}

route("/login", async () => {
  if (state.me && state.session && !state.session.mfa_required) return go("#/");
  mount(layout({ hero: brandHero(), nav: false, body: `
    <form id="f" class="list" autocomplete="on">
      <h2>Sign in</h2>
      <label class="f" for="email">Email</label>
      <input id="email" type="email" autocomplete="username" required inputmode="email">
      <label class="f" for="pw">Password</label>
      <input id="pw" type="password" autocomplete="current-password" required>
      <p id="err" class="err" role="alert"></p>
      <button class="btn big" type="submit">Sign in</button>
      <a href="#/forgot" class="btn ghost">Forgot password?</a>
      <p class="muted small">Accounts are made by an admin. There is no sign-up.</p>
    </form>` }), (el) => {
    el.querySelector("#f").addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = el.querySelector("#err");
      err.textContent = "";
      try {
        const s = await api("/api/auth/login", { method: "POST", body: { email: el.querySelector("#email").value, password: el.querySelector("#pw").value } });
        setSession(s);
        if (s.mfa_required) return go("#/mfa");
        await refreshCache();
        flush();
        go("#/");
      } catch (ex) { err.textContent = ex.message; }
    });
  });
}, { public: true });

route("/mfa", async () => {
  if (!state.session) return go("#/login");
  if (!state.session.mfa_required) return go("#/");
  let setup = "";
  if (state.session.mfa_setup_required) {
    const s = await api("/api/auth/mfa/setup");
    setup = `<div class="card"><div class="title">Set up your authenticator app</div>
      <p>Supervisors and admins need a second step at sign-in. Scan this code with an authenticator app
      (for example Google Authenticator or Microsoft Authenticator).</p>
      <div class="qr" style="text-align:center">${s.qr_svg}</div>
      <p class="muted small">Can't scan? Enter this key: <b style="word-break:break-all">${esc(s.secret)}</b></p></div>`;
  }
  mount(layout({ title: "Second step", backTo: false, nav: false, body: `${setup}
    <form id="f" class="list">
      <label class="f" for="code">6-digit code from your authenticator app</label>
      <input id="code" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="8" required>
      <p id="err" class="err" role="alert"></p>
      <button class="btn big" type="submit">Continue</button>
      <button class="btn ghost" type="button" id="out">Sign out</button>
    </form>` }), (el) => {
    el.querySelector("#code").focus();
    el.querySelector("#out").onclick = async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); setSession(null); go("#/login"); };
    el.querySelector("#f").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        setSession(await api("/api/auth/mfa", { method: "POST", body: { code: el.querySelector("#code").value } }));
        await refreshCache();
        go("#/");
      } catch (ex) { el.querySelector("#err").textContent = ex.message; }
    });
  });
}, { public: true });

route("/set-password/(.+)", async (token) => {
  mount(layout({ hero: brandHero(), nav: false, body: `
    <form id="f" class="list">
      <h2>Set your password</h2>
      <p class="muted">Use at least 10 characters. A short sentence is easy to remember.</p>
      <label class="f" for="pw">New password</label>
      <input id="pw" type="password" autocomplete="new-password" required minlength="10">
      <label class="f" for="pw2">Type it again</label>
      <input id="pw2" type="password" autocomplete="new-password" required>
      <p id="err" class="err" role="alert"></p>
      <button class="btn big" type="submit">Save password</button>
    </form>` }), (el) => {
    el.querySelector("#f").addEventListener("submit", async (e) => {
      e.preventDefault();
      const pw = el.querySelector("#pw").value;
      if (pw !== el.querySelector("#pw2").value) { el.querySelector("#err").textContent = "The two passwords don't match."; return; }
      try {
        const r = await api("/api/auth/set-password", { method: "POST", body: { token, password: pw } });
        setSession(null);
        toast("Password saved. Sign in now.");
        go("#/login");
        setTimeout(() => { const em = document.getElementById("email"); if (em) em.value = r.email; }, 50);
      } catch (ex) { el.querySelector("#err").textContent = ex.message; }
    });
  });
}, { public: true });

route("/forgot", async () => {
  mount(layout({ title: "Forgot password", nav: false, body: `
    <form id="f" class="list">
      <p>Enter your email. If you have an account, we'll email you a link to set a new password.</p>
      <label class="f" for="email">Email</label>
      <input id="email" type="email" required>
      <p id="msg" role="status"></p>
      <button class="btn big" type="submit">Send link</button>
      <p class="muted small">No email? Ask an admin to reset your password.</p>
    </form>` }), (el) => {
    el.querySelector("#f").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const r = await api("/api/auth/forgot", { method: "POST", body: { email: el.querySelector("#email").value } });
        el.querySelector("#msg").textContent = r.message;
      } catch (ex) { el.querySelector("#msg").textContent = ex.message; }
    });
  });
}, { public: true });
