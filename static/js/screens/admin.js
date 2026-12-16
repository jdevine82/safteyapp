// Admin: users and permissions, company and connections, server and usage, audit log, library queue.
import { api } from "../api.js";
import { go, layout, mount, route, state } from "../core.js";
import { esc, fmtDate, toast } from "../ui.js";

// Admin pages lock after inactivity: ask for the authenticator code, then reload the page.
window.addEventListener("b2b:admin-locked", () => {
  const back = location.hash;
  mount(layout({ title: "Admin locked", body: `<div class="card"><div class="title">Enter your code to unlock admin pages</div>
    <p class="muted">Admin pages lock after a period of inactivity.</p>
    <input id="code" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="8">
    <button class="btn block" id="go" style="margin-top:8px">Unlock</button></div>` }), (el) => {
    el.querySelector("#code").focus();
    el.querySelector("#go").onclick = async () => {
      try { await api("/api/auth/unlock-admin", { method: "POST", body: { code: el.querySelector("#code").value } }); go(back); }
      catch (e) { toast(e.message); }
    };
  });
});

const adminOnly = () => { if (state.me.role !== "admin") { go("#/"); return true; } return false; };

route("/admin", async () => {
  if (adminOnly()) return;
  mount(layout({ title: "Admin", backTo: false, body: `<div class="list">
    <a class="card link" href="#/admin/users"><div class="title">Users and permissions</div><div class="muted">Add people, roles, approval switches, login resets</div></a>
    <a class="card link" href="#/admin/company"><div class="title">Company and connections</div><div class="muted">Logo, letterhead, ServiceM8, SMS, other settings</div></a>
    <a class="card link" href="#/admin/server"><div class="title">Server and usage</div><div class="muted">Disk, memory, backups, certificate, AI usage</div></a>
    <a class="card link" href="#/admin/swms"><div class="title">SWMS settings</div><div class="muted">Risk matrix bands and wording, high-risk categories, sign-on statement</div></a>
    <a class="card link" href="#/licences"><div class="title">Licence register</div><div class="muted">Check and verify licences and tickets</div></a>
    <a class="card link" href="#/admin/library"><div class="title">Library review queue</div><div class="muted">Controls and hazards added on site</div></a>
    <a class="card link" href="#/admin/audit"><div class="title">Audit log</div><div class="muted">Who did what and when</div></a>
    <a class="card link" href="#/incidents"><div class="title">Incident register</div></a></div>` }));
}, { online: true });

route("/admin/users", async () => {
  if (adminOnly()) return;
  const r = await api("/api/users");
  const sw = (u, key, label, sub) => `<label class="check"><input type="checkbox" data-u="${u.id}" data-k="${key}" ${u[key] ? "checked" : ""} ${u.active ? "" : "disabled"}>
    <span><span class="t">${label}</span><span class="s">${sub}</span></span></label>`;
  const role = (u) => u.is_apprentice ? "Apprentice" : u.role[0].toUpperCase() + u.role.slice(1);
  mount(layout({ title: "Users and permissions", body: `
    <p class="muted">Admins choose who can approve. Every change is logged.</p>
    <div class="card"><div class="muted small">RULE FOR EVERYONE</div>
      <label class="check" style="border:0;padding:0"><input type="checkbox" id="author" ${r.author_rule ? "checked" : ""}>
      <span><span class="t">Authors cannot approve their own SWMS</span><span class="s">A second person must approve. ${r.swms_approvers < 2 && r.author_rule ? "You need at least two people with the SWMS switch on." : ""}</span></span></label>
      <label class="check" style="border:0;padding:0"><input type="checkbox" id="author_sog" ${r.author_rule_sogs ? "checked" : ""}>
      <span><span class="t">Authors cannot publish their own SOGs</span><span class="s">A second approver must check each SOG.</span></span></label></div>
    ${r.users.map((u) => `<details class="card" ${u.active ? "" : 'style="opacity:.6"'}><summary class="row"><span class="title grow">${esc(u.name)}</span>
        <span class="chip ${u.role === "admin" ? "blue" : ""}">${role(u)}</span>${u.active ? "" : '<span class="chip red">Inactive</span>'}${u.has_password ? "" : '<span class="chip amber">No password yet</span>'}</summary>
      <div class="muted small">${esc(u.email)}${u.phone ? " · " + esc(u.phone) : ""} · ${u.devices} device(s) signed in${u.sm8_linked ? " · linked to ServiceM8" : ""}${u.mfa_enabled ? " · authenticator set up" : ""}</div>
      <div class="list" style="margin-top:8px">
        ${sw(u, "can_approve_swms", "Can approve SWMS", "Makes a SWMS valid for use")}
        ${sw(u, "can_approve_sogs", "Can approve SOGs", "Makes a SOG valid for use")}
        ${sw(u, "can_approve_forms", "Can approve forms", "Makes a form valid for use")}
        <label class="f">Role</label><select data-role="${u.id}">
          <option value="worker" ${u.role === "worker" && !u.is_apprentice ? "selected" : ""}>Worker</option>
          <option value="apprentice" ${u.is_apprentice ? "selected" : ""}>Apprentice (worker)</option>
          <option value="supervisor" ${u.role === "supervisor" ? "selected" : ""}>Supervisor</option>
          <option value="admin" ${u.role === "admin" ? "selected" : ""}>Admin</option></select>
        <label class="f">Mobile number (for SMS alerts)</label><div class="row"><input type="tel" data-phone="${u.id}" value="${esc(u.phone || "")}" class="grow"><button class="btn small" data-savephone="${u.id}">Save</button></div>
        <div class="row wrap">
          <button class="btn small secondary" data-act="reset-password" data-id="${u.id}">Reset password</button>
          <button class="btn small secondary" data-act="reset-mfa" data-id="${u.id}">Reset authenticator</button>
          <button class="btn small secondary" data-act="sign-out-everywhere" data-id="${u.id}">Sign out everywhere</button>
          <button class="btn small ${u.active ? "danger" : ""}" data-active="${u.id}" data-to="${!u.active}">${u.active ? "Deactivate" : "Reactivate"}</button>
        </div><div data-link="${u.id}"></div>
      </div></details>`).join("")}
    <details class="card"><summary class="title">Add a user</summary>
      <label class="f" for="nn">Name</label><input id="nn" type="text">
      <label class="f" for="ne">Email</label><input id="ne" type="email">
      <label class="f" for="np">Mobile (optional)</label><input id="np" type="tel">
      <label class="f" for="nr">Role</label><select id="nr"><option value="worker">Worker</option><option value="apprentice">Apprentice (worker)</option><option value="supervisor">Supervisor</option><option value="admin">Admin</option></select>
      <button class="btn block" id="add" style="margin-top:8px">Add user</button><div id="newlink"></div></details>` }), (el) => {
    const showLink = (box, r) => {
      box.innerHTML = `<div class="card green" style="margin-top:8px"><div class="title">${r.emailed ? "Emailed them a link." : "Send them this link"}</div>
        <p class="small" style="word-break:break-all">${esc(r.set_password_link)}</p><button class="btn small" data-copy>Copy link</button><div class="muted small">It works once and expires in 3 days.</div></div>`;
      box.querySelector("[data-copy]").onclick = () => navigator.clipboard.writeText(r.set_password_link).then(() => toast("Copied"));
    };
    const patch = async (id, body) => { try { await api(`/api/users/${id}`, { method: "PATCH", body }); toast("Saved"); } catch (e) { toast(e.message); go("#/admin/users"); } };
    el.querySelector("#author_sog").onchange = async (e) => { await api("/api/admin/other-settings", { method: "PUT", body: { author_cannot_approve_sogs: e.target.checked } }); toast("Saved"); };
    el.querySelector("#author").onchange = async (e) => { await api("/api/admin/other-settings", { method: "PUT", body: { author_cannot_approve_swms: e.target.checked } }); toast("Saved"); };
    el.querySelectorAll("[data-k]").forEach((c) => c.onchange = () => patch(c.dataset.u, { [c.dataset.k]: c.checked }));
    el.querySelectorAll("[data-role]").forEach((s) => s.onchange = () => patch(s.dataset.role,
      s.value === "apprentice" ? { role: "worker", is_apprentice: true } : { role: s.value, is_apprentice: false }));
    el.querySelectorAll("[data-savephone]").forEach((b) => b.onclick = () => patch(b.dataset.savephone, { phone: el.querySelector(`[data-phone="${b.dataset.savephone}"]`).value }));
    el.querySelectorAll("[data-active]").forEach((b) => b.onclick = async () => { await patch(b.dataset.active, { active: b.dataset.to === "true" }); go("#/admin/users"); });
    el.querySelectorAll("[data-act]").forEach((b) => b.onclick = async () => {
      try {
        const r = await api(`/api/users/${b.dataset.id}/${b.dataset.act}`, { method: "POST" });
        if (r.set_password_link) showLink(el.querySelector(`[data-link="${b.dataset.id}"]`), r);
        else toast(b.dataset.act === "reset-mfa" ? "Authenticator reset. They set it up again at next sign-in." : `Signed out of ${r.signed_out} device(s)`);
      } catch (e) { toast(e.message); }
    });
    el.querySelector("#add").onclick = async () => {
      const role = el.querySelector("#nr").value;
      try {
        const r = await api("/api/users", { method: "POST", body: { name: el.querySelector("#nn").value, email: el.querySelector("#ne").value,
          phone: el.querySelector("#np").value || null, role: role === "apprentice" ? "worker" : role, is_apprentice: role === "apprentice" } });
        showLink(el.querySelector("#newlink"), r);
      } catch (e) { toast(e.message); }
    };
  });
}, { online: true });

route("/admin/company", async () => {
  if (adminOnly()) return;
  const s = await api("/api/admin/settings");
  const lh = s.letterhead, sm = s.servicem8, o = s.other;
  const field = (k, label) => `<label class="f" for="lh-${k}">${label}</label><input id="lh-${k}" type="text" value="${esc(lh[k] || "")}">`;
  const last = sm.last_sync;
  mount(layout({ title: "Company and connections", body: `
    <p class="muted">Used on every PDF. Change it here once and new documents use it.</p>
    <section class="card"><h3 style="margin-top:0">Logo</h3>
      ${state.branding && state.branding.logo ? `<div style="background:var(--blue);padding:12px;border-radius:8px"><img src="${esc(state.branding.logo)}" alt="Current logo" style="max-height:60px"></div>` : '<p class="muted">No logo yet.</p>'}
      <p class="muted small">PNG or JPG, on a plain or clear background.</p>
      <div class="row"><input type="file" id="logo" accept="image/png,image/jpeg" class="grow"><button class="btn small" id="uplogo">Upload</button>
      ${lh.logo_file_id ? '<button class="btn small ghost" id="rmlogo">Remove</button>' : ""}</div></section>
    <section class="card"><h3 style="margin-top:0">Letterhead details</h3>
      ${field("business_name", "Business name")}${field("tagline", "Tagline")}${field("address", "Address")}${field("phone", "Phone")}${field("abn", "ABN")}${field("licence_numbers", "Licence numbers")}
      <div class="row" style="margin-top:10px"><button class="btn secondary grow" id="preview">Preview a PDF</button><button class="btn grow" id="savelh">Save</button></div>
      <p class="muted small">Signed documents keep the letterhead they were made with.</p></section>
    <section class="card"><h3 style="margin-top:0">ServiceM8</h3>
      <div class="row">${sm.connected ? `<span class="chip green">Key saved ····${esc(sm.last4)}</span>` : '<span class="chip amber">Not connected</span>'}
        ${sm.last_test_ok === false ? '<span class="chip red">Last test failed</span>' : ""}</div>
      <p class="muted small">Stored encrypted on the server. It is never shown again after saving.${sm.last_tested_at ? ` Last tested ${fmtDate(sm.last_tested_at)}.` : ""}
        ${last ? ` Last sync ${fmtDate(last.at)}: ${last.ok ? `${last.jobs} jobs, ${last.staff_matched} staff matched by email` : esc(last.error)}.` : ""} ${sm.outbox_pending ? `${sm.outbox_pending} PDFs or notes waiting to send.` : ""}</p>
      <label class="f" for="smkey">${sm.connected ? "Replace key" : "API key"}</label><input id="smkey" type="password" autocomplete="off">
      <div class="row wrap" style="margin-top:8px"><button class="btn small" id="savekey">Save key</button>
        ${sm.connected ? '<button class="btn small secondary" id="testkey">Test connection</button><button class="btn small secondary" id="sync">Sync jobs now</button><button class="btn small ghost" id="rmkey">Remove</button>' : ""}</div></section>
    <section class="card"><h3 style="margin-top:0">SMS alerts (Mobile Message)</h3>
      <p class="muted small">Used for missed lone-worker check-ins and serious incidents. Find the API username and password in Mobile Message under Settings, API.</p>
      ${s.sms.configured ? `<span class="chip green">Set up, sender ${esc(s.sms.sender || "")}</span>` : '<span class="chip amber">Not set up</span>'}
      <label class="f" for="smsu">API username</label><input id="smsu" type="text" autocomplete="off">
      <label class="f" for="smsp">API password</label><input id="smsp" type="password" autocomplete="off">
      <label class="f" for="smss">Sender ID</label><input id="smss" type="text" value="${esc(s.sms.sender || "")}" placeholder="Approved sender name or number">
      <div class="row wrap" style="margin-top:8px"><button class="btn small" id="savesms">Save</button>
        ${s.sms.configured ? '<button class="btn small secondary" id="testsms">Send me a test SMS</button><button class="btn small ghost" id="rmsms">Remove</button>' : ""}</div></section>
    <section class="card"><h3 style="margin-top:0">Other settings</h3>
      <label class="f" for="rns">Residual risk that needs a supervisor</label>
      <select id="rns"><option value="high" ${o.residual_needs_supervisor === "high" ? "selected" : ""}>High</option><option value="medium" ${o.residual_needs_supervisor === "medium" ? "selected" : ""}>Medium or high</option></select>
      <label class="f" for="civ">Default check-in interval (minutes)</label><input id="civ" type="number" value="${o.checkin_default_interval_minutes}">
      <label class="f" for="srm">SWMS review period (months)</label><input id="srm" type="number" value="${o.swms_review_months}">
      <label class="f" for="aid">Daily AI suggestion limit</label><input id="aid" type="number" value="${o.ai_daily_limit}">
      <label class="f" for="aim">Monthly AI spend limit (US$)</label><input id="aim" type="number" value="${o.ai_monthly_limit_usd}">
      <button class="btn block" id="saveother" style="margin-top:8px">Save</button></section>` }), (el) => {
    const run = (sel, fn) => { const b = el.querySelector(sel); if (b) b.onclick = async () => { try { await fn(); } catch (e) { toast(e.message, 5000); } }; };
    const lhBody = () => Object.fromEntries(["business_name", "tagline", "address", "phone", "abn", "licence_numbers"].map((k) => [k, el.querySelector(`#lh-${k}`).value]));
    run("#savelh", async () => { await api("/api/admin/letterhead", { method: "PUT", body: lhBody() }); state.branding = await api("/api/branding"); toast("Saved"); });
    run("#preview", async () => {
      const r = await api("/api/admin/letterhead/preview", { method: "POST", body: lhBody(), raw: true });
      window.open(URL.createObjectURL(await r.blob()), "_blank");
    });
    run("#uplogo", async () => {
      const f = el.querySelector("#logo").files[0]; if (!f) return toast("Choose a file first.");
      const fd = new FormData(); fd.append("file", f);
      await api("/api/admin/logo", { method: "POST", form: fd }); state.branding = await api("/api/branding"); go("#/admin/company"); toast("Logo saved");
    });
    run("#rmlogo", async () => { await api("/api/admin/logo", { method: "DELETE" }); state.branding = await api("/api/branding"); go("#/admin/company"); });
    run("#savekey", async () => { await api("/api/admin/servicem8-key", { method: "PUT", body: { api_key: el.querySelector("#smkey").value } }); toast("Key saved. Test the connection next."); go("#/admin/company"); });
    run("#testkey", async () => { const r = await api("/api/admin/servicem8-test", { method: "POST" }); toast(r.message, 5000); });
    run("#sync", async () => { const r = await api("/api/admin/servicem8-sync", { method: "POST" }); toast(r.ok ? `Synced ${r.jobs} jobs` : r.error, 5000); go("#/admin/company"); });
    run("#rmkey", async () => { await api("/api/admin/servicem8-key", { method: "DELETE" }); go("#/admin/company"); });
    run("#savesms", async () => { await api("/api/admin/sms", { method: "PUT", body: { username: el.querySelector("#smsu").value, password: el.querySelector("#smsp").value, sender: el.querySelector("#smss").value } }); toast("SMS saved"); go("#/admin/company"); });
    run("#testsms", async () => { const r = await api("/api/admin/sms-test", { method: "POST" }); toast(r.ok ? "Test SMS sent" : r.error, 5000); });
    run("#rmsms", async () => { await api("/api/admin/sms", { method: "DELETE" }); go("#/admin/company"); });
    run("#saveother", async () => {
      await api("/api/admin/other-settings", { method: "PUT", body: { residual_needs_supervisor: el.querySelector("#rns").value,
        checkin_default_interval_minutes: Number(el.querySelector("#civ").value), swms_review_months: Number(el.querySelector("#srm").value),
        ai_daily_limit: Number(el.querySelector("#aid").value), ai_monthly_limit_usd: Number(el.querySelector("#aim").value) } });
      toast("Saved");
    });
  });
}, { online: true });

route("/admin/server", async () => {
  if (adminOnly()) return;
  const r = await api("/api/admin/server");
  const s = r.stats || {};
  const dot = (lvl) => `<span class="dot ${lvl || "unknown"}" aria-hidden="true"></span>`;
  const row = (label, val, sub, lvl) => `<div class="card"><div class="row">${dot(lvl)}<div class="grow"><div class="title">${label}</div><div class="muted small">${sub || ""}</div></div><b>${val}</b></div></div>`;
  const statusText = { ok: "All OK", amber: "Needs attention", red: "Action needed" }[r.status] || "Server figures not available yet";
  const ai = r.ai;
  mount(layout({ title: "Server and usage", body: `
    <div class="card ${r.status === "ok" ? "green" : r.status === "red" ? "red" : r.status === "amber" ? "amber" : ""}"><div class="title">${statusText}</div>
      <div class="muted small">${s.updated_at ? `Updated ${fmtDate(s.updated_at)}` : esc(r.stats_error || "")}</div></div>
    <h3>Server</h3>
    ${r.stats ? `${row("Disk", `${s.disk_used_pct}% used`, `${s.disk_free_gb} GB free of ${s.disk_total_gb} GB. Photos and PDFs use ${s.files_gb} GB.`, r.checks.disk)}
      ${row("Memory", `${s.mem_used_pct}% used`, `${s.mem_used_gb} GB of ${s.mem_total_gb} GB`, r.checks.memory)}
      ${row("CPU load", `${s.cpu_load_pct}%`, "Average over the last 15 minutes", "ok")}
      ${row("Last backup", s.last_backup_at ? fmtDate(s.last_backup_at) : "None yet", s.last_backup_offsite ? "Copied off the server" : "Not copied off the server", r.checks.backup || "red")}
      ${row("HTTPS certificate", s.cert_days_left != null ? `Renews in ${s.cert_days_left} days` : "-", "", r.checks.certificate)}
      ${row("Uptime", s.uptime_days != null ? `${s.uptime_days} days` : "-", "", "ok")}` : `<div class="notice">${esc(r.stats_error)}</div>`}
    <h3>AI (Claude) usage</h3>
    ${row("Calls today", `${ai.calls_today} of ${ai.daily_limit}`, "Daily limit you set in Settings", "ok")}
    ${row("Calls this month", ai.calls_month, "", "ok")}
    ${row("Failed calls this month", ai.failed_month, "", ai.failed_month ? "amber" : "ok")}
    ${row("Spend this month, estimated", `US$${ai.spend_month_usd_estimate.toFixed(2)}`, `Monthly limit US$${ai.monthly_limit_usd}`, "ok")}
    <div class="notice">AI suggestions arrive in phase 3, so these stay at zero for now. The estimate is worked out from the tokens each call used; check the real bill in the Claude Console.</div>
    <div class="row"><button class="btn secondary grow" id="ref">Refresh now</button><a class="btn secondary grow" href="${esc(ai.console_billing_url)}" target="_blank" rel="noopener">Open Claude Console billing</a></div>` }), (el) => {
    el.querySelector("#ref").onclick = () => go("#/admin/server");
  });
}, { online: true });

route("/admin/audit", async () => {
  if (adminOnly()) return;
  const rows = await api("/api/admin/audit?limit=200");
  mount(layout({ title: "Audit log", body: `<table class="t"><thead><tr><th>When</th><th>Who</th><th>What</th></tr></thead><tbody>
    ${rows.map((a) => `<tr><td>${fmtDate(a.at)}</td><td>${esc(a.who)}</td><td>${esc(a.action)}${a.entity ? ` <span class="muted small">${esc(a.entity)} ${esc(a.entity_id || "")}</span>` : ""}</td></tr>`).join("")}
    </tbody></table>` }));
}, { online: true });

route("/admin/library", async () => {
  if (adminOnly()) return;
  const q = await api("/api/admin/library-queue");
  const item = (kind, it, label, sub) => `<div class="card"><div class="title">${esc(label)}</div><div class="muted small">${esc(sub)}</div>
    <input type="text" data-edit="${kind}-${it.id}" value="${esc(label)}" style="margin-top:6px">
    <div class="row" style="margin-top:6px"><button class="btn small" data-rev="${kind}/${it.id}" data-d="approve">Approve</button><button class="btn small ghost" data-rev="${kind}/${it.id}" data-d="reject">Reject</button></div></div>`;
  mount(layout({ title: "Library review queue", body: `
    <p class="muted">Controls and hazards workers added on site. Only approved items are offered to other people.</p>
    <h3>Controls</h3>${q.controls.map((c) => item("control", c, c.text, `For "${c.hazard}", added by ${c.added_by}`)).join("") || '<div class="muted">None waiting.</div>'}
    <h3>Hazards</h3>${q.hazards.map((h) => item("hazard", h, h.name, `Added by ${h.added_by}`)).join("") || '<div class="muted">None waiting.</div>'}` }), (el) => {
    el.querySelectorAll("[data-rev]").forEach((b) => b.onclick = async () => {
      const [kind, id] = b.dataset.rev.split("/");
      await api(`/api/admin/library-queue/${kind}/${id}`, { method: "POST", body: { decision: b.dataset.d, text: el.querySelector(`[data-edit="${kind}-${id}"]`).value } });
      toast(b.dataset.d === "approve" ? "Approved" : "Rejected"); go("#/admin/library");
    });
  });
}, { online: true });
