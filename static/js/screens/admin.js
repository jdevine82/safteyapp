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
    <a class="card link" href="#/admin/library-editor"><div class="title">Library editor</div><div class="muted">Add, edit and retire tasks, hazards and controls, and choose which hazards go with each task</div></a>
    <a class="card link" href="#/admin/library"><div class="title">Library review queue</div><div class="muted">Items added on site and by AI, habits to make standard, stale items, measures</div></a>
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
        ${last ? ` Last sync ${fmtDate(last.at)}: ${last.ok ? `${last.jobs} jobs${last.open_jobs != null ? ` (${last.open_jobs} open, ${last.queued_jobs} in someone's queue)` : ""}, ${last.staff_matched} staff matched by email` : esc(last.error)}.` : ""} ${sm.outbox_pending ? `${sm.outbox_pending} PDFs or notes waiting to send.` : ""}</p>
      <label class="f" for="smkey">${sm.connected ? "Replace key" : "API key"}</label><input id="smkey" type="password" autocomplete="off">
      <div class="row wrap" style="margin-top:8px"><button class="btn small" id="savekey">Save key</button>
        ${sm.connected ? '<button class="btn small secondary" id="testkey">Test connection</button><button class="btn small secondary" id="sync">Sync jobs now</button><button class="btn small ghost" id="rmkey">Remove</button>' : ""}</div>
      ${sm.connected ? '<h3>Job queues</h3><p class="muted small">Each worker sees the jobs in their own queue first. Queues are matched to people by name; fix any that are wrong here.</p><div id="queues" class="muted small">Loading queues...</div>' : ""}</section>
    <section class="card"><h3 style="margin-top:0">SMS alerts (Mobile Message)</h3>
      <p class="muted small">Used for missed lone-worker check-ins and serious incidents. Find the API username and password in Mobile Message under Settings, API.</p>
      ${s.sms.configured ? `<span class="chip green">Set up, sender ${esc(s.sms.sender || "")}</span>` : '<span class="chip amber">Not set up</span>'}
      <label class="f" for="smsu">API username</label><input id="smsu" type="text" autocomplete="off">
      <label class="f" for="smsp">API password</label><input id="smsp" type="password" autocomplete="off">
      <label class="f" for="smss">Sender ID</label><input id="smss" type="text" value="${esc(s.sms.sender || "")}" placeholder="Approved sender name or number">
      <div class="row wrap" style="margin-top:8px"><button class="btn small" id="savesms">Save</button>
        ${s.sms.configured ? '<button class="btn small ghost" id="rmsms">Remove</button>' : ""}</div>
      <h3>Test it</h3>
      ${s.sms.configured ? `<label class="f" for="smsto">Send a test SMS to</label>
        <div class="row"><input id="smsto" type="tel" class="grow" value="${esc(state.me.phone || "")}" placeholder="04xx xxx xxx"><button class="btn small" id="testsms">Send test</button></div>
        <p class="muted small" id="smsres">Uses one SMS credit.</p>` : '<p class="muted small">Save the username, password and sender first, then a test button appears here.</p>'}</section>
    <section class="card"><h3 style="margin-top:0">Other settings</h3>
      <label class="f" for="rns">Residual risk that needs a supervisor</label>
      <select id="rns"><option value="high" ${o.residual_needs_supervisor === "high" ? "selected" : ""}>High</option><option value="medium" ${o.residual_needs_supervisor === "medium" ? "selected" : ""}>Medium or high</option></select>
      <label class="f" for="civ">Default check-in interval (minutes, 10 to 240)</label><input id="civ" type="number" value="${o.checkin_default_interval_minutes}">
      <label class="f" for="cgr">Grace after a check-in is due before supervisors are alerted (minutes, 1 to 60)</label><input id="cgr" type="number" min="1" max="60" value="${o.checkin_grace_minutes}">
      <label class="f" for="clw">Wait between alert steps: supervisors, then all staff by SMS (minutes, 1 to 30)</label><input id="clw" type="number" min="1" max="30" value="${o.checkin_layer_wait_minutes}">
      <label class="f" for="srm">SWMS review period (months)</label><input id="srm" type="number" value="${o.swms_review_months}">
      <button class="btn block" id="saveother" style="margin-top:8px">Save</button></section>
    <section class="card"><h3 style="margin-top:0">AI suggestions (Claude)</h3>
      <p class="muted small">Used for "Suggest from photo" on the Take 5 and the extra suggestions on the home screen. Get a key from the Claude Console under API keys. If AI is off, over a limit or unreachable, the app keeps working from the library.</p>
      <div class="row">${s.ai.connected ? `<span class="chip green">Key saved ····${esc(s.ai.last4)}</span>` : '<span class="chip amber">Not connected</span>'}
        ${s.ai.last_test_ok === false ? '<span class="chip red">Last test failed</span>' : s.ai.last_test_ok ? '<span class="chip green">Test passed</span>' : ""}</div>
      <label class="f" for="aikey">${s.ai.connected ? "Replace key" : "Claude API key"}</label><input id="aikey" type="password" autocomplete="off" placeholder="sk-ant-...">
      <div class="row wrap" style="margin-top:8px"><button class="btn small" id="saveaikey">Save key</button>
        ${s.ai.connected ? '<button class="btn small secondary" id="testaikey">Test connection</button><button class="btn small ghost" id="rmaikey">Remove</button>' : ""}</div>
      <label class="check" style="margin-top:10px"><input type="checkbox" id="aion" ${o.ai_enabled ? "checked" : ""}><span><span class="t">AI suggestions on</span><span class="s">Turn off to use the library only</span></span></label>
      <label class="f" for="aimodel">Model</label><select id="aimodel">${s.ai.models.map((m) => `<option value="${m.id}" ${o.ai_model === m.id ? "selected" : ""}>${esc(m.label)}</option>`).join("")}</select>
      <label class="f" for="aiu">AI calls per person per day</label><input id="aiu" type="number" min="0" value="${o.ai_user_daily_limit}">
      <label class="f" for="aid">AI calls per day, whole company</label><input id="aid" type="number" min="0" value="${o.ai_daily_limit}">
      <label class="f" for="aim">Monthly AI spend limit (US$, estimated)</label><input id="aim" type="number" min="0" value="${o.ai_monthly_limit_usd}">
      <h3>Learning from past use</h3>
      <p class="muted small">A control or hazard workers keep using becomes a candidate in the library review queue once it's used on this many jobs by this many different people.</p>
      <div class="row"><div class="grow"><label class="f" for="lmj">Jobs</label><input id="lmj" type="number" min="1" value="${o.learning_min_jobs}"></div>
        <div class="grow"><label class="f" for="lmw">Workers</label><input id="lmw" type="number" min="1" value="${o.learning_min_workers}"></div></div>
      <button class="btn block" id="saveai" style="margin-top:8px">Save</button></section>` }), (el) => {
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
    const qbox = el.querySelector("#queues");
    const drawQueues = (r) => {
      if (!r.queues.length) { qbox.textContent = "No queues yet. Press Sync jobs now."; return; }
      qbox.className = "";
      qbox.innerHTML = r.queues.map((q) => `<div class="row" style="margin:6px 0"><div class="grow"><b>${esc(q.name)}</b><div class="muted small">${q.jobs} job(s)${q.chosen ? " · set by you" : q.user_id ? " · matched by name" : ""}</div></div>
        <select data-q="${esc(q.uuid)}" aria-label="Whose queue is ${esc(q.name)}"><option value="">Nobody</option>${r.users.map((u) => `<option value="${u.id}" ${q.user_id === u.id ? "selected" : ""}>${esc(u.name)}</option>`).join("")}${q.chosen ? '<option value="auto">Match by name again</option>' : ""}</select></div>`).join("");
      qbox.querySelectorAll("select").forEach((sel) => sel.onchange = async () => {
        try {
          const v = sel.value;
          const body = v === "auto" ? { queue_uuid: sel.dataset.q, auto: true } : { queue_uuid: sel.dataset.q, user_id: v ? Number(v) : null };
          drawQueues(await api("/api/admin/servicem8-queues", { method: "PUT", body })); toast("Queue updated");
        } catch (e) { toast(e.message, 5000); }
      });
    };
    if (qbox) api("/api/admin/servicem8-queues").then(drawQueues).catch((e) => { qbox.textContent = e.message; });
    run("#savesms", async () => { await api("/api/admin/sms", { method: "PUT", body: { username: el.querySelector("#smsu").value, password: el.querySelector("#smsp").value, sender: el.querySelector("#smss").value } }); toast("SMS saved"); go("#/admin/company"); });
    run("#testsms", async () => {
      const res = el.querySelector("#smsres");
      res.textContent = "Sending...";
      try {
        const r = await api("/api/admin/sms-test", { method: "POST", body: { phone: el.querySelector("#smsto").value } });
        res.textContent = r.ok ? "Sent. Check the phone; it can take a minute to arrive." : `Not sent: ${r.error}`;
        res.className = r.ok ? "small" : "err small";
      } catch (e) { res.textContent = `Not sent: ${e.message}`; res.className = "err small"; }
    });
    run("#rmsms", async () => { await api("/api/admin/sms", { method: "DELETE" }); go("#/admin/company"); });
    run("#saveother", async () => {
      await api("/api/admin/other-settings", { method: "PUT", body: { residual_needs_supervisor: el.querySelector("#rns").value,
        checkin_default_interval_minutes: Number(el.querySelector("#civ").value),
        checkin_grace_minutes: Number(el.querySelector("#cgr").value), checkin_layer_wait_minutes: Number(el.querySelector("#clw").value), swms_review_months: Number(el.querySelector("#srm").value) } });
      toast("Saved");
    });
    run("#saveaikey", async () => { await api("/api/admin/ai-key", { method: "PUT", body: { api_key: el.querySelector("#aikey").value } }); toast("Key saved. Test the connection next."); go("#/admin/company"); });
    run("#testaikey", async () => { toast("Testing…"); const r = await api("/api/admin/ai-test", { method: "POST" }); toast(r.message, 6000); go("#/admin/company"); });
    run("#rmaikey", async () => { await api("/api/admin/ai-key", { method: "DELETE" }); go("#/admin/company"); });
    run("#saveai", async () => {
      await api("/api/admin/other-settings", { method: "PUT", body: { ai_enabled: el.querySelector("#aion").checked, ai_model: el.querySelector("#aimodel").value,
        ai_user_daily_limit: Number(el.querySelector("#aiu").value), ai_daily_limit: Number(el.querySelector("#aid").value),
        ai_monthly_limit_usd: Number(el.querySelector("#aim").value), learning_min_jobs: Number(el.querySelector("#lmj").value),
        learning_min_workers: Number(el.querySelector("#lmw").value) } });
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
    ${row("Status", !ai.key_saved ? "Not connected" : ai.enabled ? "On" : "Turned off", ai.key_saved ? `Model ${esc(ai.model)}` : "Add the Claude API key in Company and connections", ai.key_saved && ai.enabled ? "ok" : "amber")}
    ${row("Calls today", `${ai.calls_today} of ${ai.daily_limit}`, `Company daily limit. Each person can make ${ai.user_daily_limit} a day.`, ai.calls_today >= ai.daily_limit ? "red" : "ok")}
    ${row("Calls this month", ai.calls_month, Object.entries(ai.by_purpose || {}).map(([k, v]) => `${{ photo: "photo", assistant: "home screen", test: "tests" }[k] || k} ${v}`).join(", "), "ok")}
    ${row("Failed calls this month", ai.failed_month, "", ai.failed_month ? "amber" : "ok")}
    ${row("Spend this month, estimated", `US$${ai.spend_month_usd_estimate.toFixed(2)}`, `Monthly limit US$${ai.monthly_limit_usd}. AI stops for the month when it's reached.`,
      ai.spend_month_usd_estimate >= ai.monthly_limit_usd ? "red" : ai.spend_month_usd_estimate >= 0.8 * ai.monthly_limit_usd ? "amber" : "ok")}
    <div class="notice">The estimate is worked out from the tokens each call used and the published price for the model. Check the real bill in the Claude Console.</div>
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
  const LV = { eliminate: "Remove the hazard", substitute: "Substitute", isolate: "Isolate", engineer: "Engineering", administrative: "Procedure", ppe: "PPE" };
  const src = (x) => x.source === "ai" ? '<span class="chip ai">AI suggestion</span>' : '<span class="chip">Added on site</span>';
  const ev = (x) => `Used on ${x.jobs} job${x.jobs === 1 ? "" : "s"} by ${x.workers} ${x.workers === 1 ? "person" : "people"}`;
  const item = (kind, it, label, sub) => `<div class="card"><div class="row wrap"><div class="title grow">${esc(label)}</div>${src(it)}${it.meets_threshold ? '<span class="chip green">Meets threshold</span>' : ""}</div>
    <div class="muted small">${esc(sub)}. ${ev(it)}.</div>
    <label class="f">Wording</label><input type="text" data-edit="${kind}-${it.id}" value="${esc(label)}">
    ${kind === "control" ? `<label class="f">Level</label><select data-level="${it.id}">${Object.entries(LV).map(([k, v]) => `<option value="${k}" ${it.level === k ? "selected" : ""}>${v}</option>`).join("")}</select>` : ""}
    ${it.merge_options.length ? `<label class="f">Or merge into an existing ${kind}</label><select data-merge="${kind}-${it.id}"><option value="">Pick one…</option>${it.merge_options.map((o) => `<option value="${o.id}">${esc(o.text)}</option>`).join("")}</select>` : ""}
    <div class="row wrap" style="margin-top:8px"><button class="btn small" data-rev="${kind}/${it.id}" data-d="approve">Approve</button>
      ${it.merge_options.length ? `<button class="btn small secondary" data-rev="${kind}/${it.id}" data-d="merge">Merge</button>` : ""}
      <button class="btn small ghost" data-rev="${kind}/${it.id}" data-d="reject">Reject</button></div></div>`;
  const m = q.measures;
  const srcName = { library: "Library", rule: "Rules", ai: "AI", past_job: "Earlier Take 5s", user: "Picked by hand" };
  mount(layout({ title: "Library review queue", body: `
    <p class="muted">Nothing becomes a company standard until an admin approves it. Usage figures are company-wide and are never used to score workers.</p>
    <section class="card"><h3 style="margin-top:0">How suggestions are doing (last ${m.days} days)</h3>
      ${m.take5_avg_minutes != null ? `<p>Average Take 5: <b>${m.take5_avg_minutes} minutes</b> over ${m.take5_count} Take 5s.</p>` : '<p class="muted">No Take 5s yet.</p>'}
      ${Object.keys(m.by_source).length ? `<table class="t"><thead><tr><th>From</th><th>Shown</th><th>Accepted</th><th>Edited</th></tr></thead><tbody>
        ${Object.entries(m.by_source).map(([k, v]) => `<tr><td>${srcName[k] || esc(k)}</td><td>${v.shown}</td><td>${v.accepted_pct ?? "-"}%</td><td>${v.edited_pct ?? "-"}%</td></tr>`).join("")}</tbody></table>` : ""}</section>
    <h3>Controls to check</h3>
    <p class="muted small">Workers' own controls and AI suggestions they used. Candidates are used on at least ${q.thresholds.jobs} jobs by ${q.thresholds.workers} people. Signed records keep the wording they were signed with.</p>
    ${q.controls.map((c) => item("control", c, c.text, `For "${c.hazard}"${c.added_by ? `, first added by ${c.added_by}` : ""}`)).join("") || '<div class="muted">None waiting.</div>'}
    <h3>Hazards to check</h3>
    ${q.hazards.map((h) => item("hazard", h, h.name, (h.added_by ? `First added by ${h.added_by}` : "Added on site") + (h.controls.length ? `. Controls used: ${h.controls.join("; ")}` : ""))).join("") || '<div class="muted">None waiting.</div>'}
    <h3>Habits that could become standard</h3>
    <p class="muted small">Approved hazards workers keep adding for a task that doesn't list them yet.</p>
    ${q.link_candidates.map((l) => `<div class="card"><div class="title">Add "${esc(l.hazard)}" to ${esc(l.task_type)}</div>
      <div class="muted small">Used on ${l.jobs} jobs by ${l.workers} people.</div>
      <button class="btn small" data-link="${l.task_type_id}/${l.hazard_id}" data-d="add" style="margin-top:6px">Add to suggestions</button></div>`).join("") || '<div class="muted">None yet.</div>'}
    <h3>Not used lately</h3>
    <p class="muted small">Suggested for a busy task but not used on any Take 5 in the last year. Consider removing them from the task's suggestions.</p>
    ${q.stale.map((l) => `<div class="card"><div class="title">${esc(l.hazard)}</div><div class="muted small">Suggested for ${esc(l.task_type)}</div>
      <button class="btn small ghost" data-link="${l.task_type_id}/${l.hazard_id}" data-d="remove" style="margin-top:6px">Remove from this task's suggestions</button></div>`).join("") || '<div class="muted">None.</div>'}
    <h3>Linked to incidents</h3>
    <p class="muted small">Hazards and controls on Take 5s for jobs that had an incident or near miss in the last year. Check they still work.</p>
    ${q.incident_flags.map((f) => `<div class="card amber"><div class="title">${esc(f.name)}</div><div class="muted small">${f.item_type === "control" ? "Control" : "Hazard"} on jobs with ${f.incidents.map((i) => `<a href="#/incident/${i}">INC-${i}</a>`).join(", ")}</div>
      ${f.item_type === "control" ? `<button class="btn small ghost" data-retire="${f.item_id}" style="margin-top:6px">Retire this control</button>` : ""}</div>`).join("") || '<div class="muted">None.</div>'}` }), (el) => {
    el.querySelectorAll("[data-rev]").forEach((b) => b.onclick = async () => {
      const [kind, id] = b.dataset.rev.split("/");
      const body = { decision: b.dataset.d, text: el.querySelector(`[data-edit="${kind}-${id}"]`).value };
      const lv = el.querySelector(`[data-level="${id}"]`);
      if (kind === "control" && lv) body.level = lv.value;
      if (b.dataset.d === "merge") {
        const t = el.querySelector(`[data-merge="${kind}-${id}"]`).value;
        if (!t) return toast("Pick what to merge it into.");
        body.merge_into = Number(t);
      }
      try { await api(`/api/admin/library-queue/${kind}/${id}`, { method: "POST", body }); toast({ approve: "Approved", reject: "Rejected", merge: "Merged" }[b.dataset.d]); go("#/admin/library"); }
      catch (e) { toast(e.message); }
    });
    el.querySelectorAll("[data-link]").forEach((b) => b.onclick = async () => {
      const [task_type_id, hazard_id] = b.dataset.link.split("/").map(Number);
      try { await api("/api/admin/library-links", { method: "POST", body: { task_type_id, hazard_id, decision: b.dataset.d } }); toast("Saved"); go("#/admin/library"); }
      catch (e) { toast(e.message); }
    });
    el.querySelectorAll("[data-retire]").forEach((b) => b.onclick = async () => {
      try { await api(`/api/admin/library-queue/control/${b.dataset.retire}`, { method: "POST", body: { decision: "retire" } }); toast("Retired"); go("#/admin/library"); }
      catch (e) { toast(e.message); }
    });
  });
}, { online: true });
