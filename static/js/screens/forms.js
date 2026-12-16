// Forms: fill in (pre-starts, inspections, toolbox talks, permits), view, permits, and the form builder.
import { api } from "../api.js";
import { go, isSuper, layout, mount, query, route, state } from "../core.js";
import { bandChip, esc, fmtDate, getPosition, signaturePad, statusChip, takeAndUpload, toast } from "../ui.js";

const KIND_ORDER = ["prestart", "toolbox", "inspection", "permit", "form"];
const KIND_LABEL = { form: "Forms", prestart: "Pre-start checks", inspection: "Inspections", toolbox: "Toolbox talks", permit: "Permits to work" };
const isAdmin = () => state.me.role === "admin";
const canBuild = () => isAdmin() || state.me.can_approve_forms;

// ---------------------------------------------------------------- pick a form
route("/fill", async () => {
  const qp = query();
  const job = qp.get("job"), eq = qp.get("equipment"), eqKind = qp.get("kind");
  const list = await api(`/api/forms/templates${eqKind ? "?equipment_kind=" + encodeURIComponent(eqKind) : ""}`);
  const extra = (job ? "?job=" + job : "") + (eq ? (job ? "&" : "?") + "equipment=" + eq : "");
  const groups = KIND_ORDER.map((k) => [k, list.filter((t) => t.kind === k)]).filter(([, l]) => l.length);
  mount(layout({ title: "Fill in a form", body: `
    ${groups.map(([k, l]) => `<h3>${KIND_LABEL[k]}</h3><div class="list">${l.map((t) => `<a class="card link" href="#/fill/${t.id}${extra}">
      <div class="title">${esc(t.name)}</div><div class="muted small">${esc(t.description || "")}</div></a>`).join("")}</div>`).join("")
      || `<div class="muted">No forms are published yet.${canBuild() ? ' Approve the starter forms in the <a href="#/form-builder?status=draft">form builder</a>.' : ""}</div>`}` }));
}, { online: true });

// ---------------------------------------------------------------- fill in
route("/fill/(\\d+)", async (tid) => {
  const qp = query();
  const job = qp.get("job"), eq = qp.get("equipment");
  const st = await api(`/api/forms/templates/${tid}/start${job || eq ? "?" : ""}${job ? "job_id=" + job : ""}${job && eq ? "&" : ""}${eq ? "equipment_id=" + eq : ""}`);
  const [staff, jobs, equipment] = await Promise.all([api("/api/users/staff"), api("/api/jobs?scope=week"),
    st.fields.some((f) => f.type === "equipment") ? api("/api/equipment") : Promise.resolve([])]);
  const t = st.template;
  const ctx = st.context;
  const ans = {};
  if (ctx.equipment) st.fields.filter((f) => f.type === "equipment").forEach((f) => { ans[f.key] = ctx.equipment.id; });
  const pads = {};
  const attendees = {}; // key -> [{user_id, name, pad}]
  const actions = {}; // key -> [{title, owner_id, due_date}]

  const fieldHtml = (f) => {
    const req = f.required ? ' <span class="err">*</span>' : "";
    const help = f.help ? `<div class="muted small">${esc(f.help)}</div>` : "";
    const ex = f.example_photo ? `<div class="thumbs"><img src="${esc(f.example_photo)}" alt="Example"></div>` : "";
    const head = `<div class="title">${esc(f.label)}${req}</div>${help}${ex}`;
    switch (f.type) {
      case "heading": return `<h3>${esc(f.label)}</h3>${help}`;
      case "yesno": return `<section class="card" data-f="${f.key}">${head}<div class="seg">${["yes", "no", "na"].map((v) => `<button type="button" class="${v === "yes" ? "low" : v === "no" ? "high" : ""}" data-yn="${f.key}" data-v="${v}" aria-pressed="${ans[f.key] === v}">${{ yes: "Yes", no: "No", na: "N/A" }[v]}</button>`).join("")}</div>
        <div id="no-${f.key}" ${ans[f.key] === "no" ? "" : "hidden"} style="margin-top:8px"><label class="f">What's wrong?</label><textarea data-note="${f.key}" style="min-height:56px"></textarea>
        <button class="btn small secondary" data-ph="${f.key}__photos">Photo of the problem${f.on_no && f.on_no.photo ? " (needed)" : ""}</button><div class="thumbs" id="th-${f.key}__photos"></div>
        ${f.on_no && f.on_no.out_of_service ? '<div class="small err">A No takes this equipment out of service.</div>' : ""}${f.on_no && f.on_no.action ? '<div class="small muted">A repair action will be created.</div>' : ""}</div></section>`;
      case "tick": return `<label class="check" data-f="${f.key}"><input type="checkbox" data-in="${f.key}"><span class="t">${esc(f.label)}${req}</span></label>${help}`;
      case "text": return `<div data-f="${f.key}"><label class="f">${esc(f.label)}${req}</label>${help}<input type="text" data-in="${f.key}"></div>`;
      case "textarea": return `<div data-f="${f.key}"><label class="f">${esc(f.label)}${req}</label>${help}<textarea data-in="${f.key}"></textarea></div>`;
      case "number": return `<div data-f="${f.key}"><label class="f">${esc(f.label)}${req}</label>${help}<input type="number" step="any" inputmode="decimal" data-in="${f.key}"></div>`;
      case "date": return `<div data-f="${f.key}"><label class="f">${esc(f.label)}${req}</label>${help}<input type="date" data-in="${f.key}"></div>`;
      case "choice": return `<div data-f="${f.key}"><label class="f">${esc(f.label)}${req}</label>${help}<select data-in="${f.key}"><option value="">Choose</option>${f.options.map((o) => `<option>${esc(o)}</option>`).join("")}</select></div>`;
      case "photo": return `<section class="card" data-f="${f.key}">${head}<button class="btn small secondary" data-ph="${f.key}">Take photo</button><div class="thumbs" id="th-${f.key}"></div></section>`;
      case "signature": return `<section class="card" data-f="${f.key}">${head}<canvas class="sigpad" data-sig="${f.key}" aria-label="Sign here"></canvas><button class="btn small ghost" data-clr="${f.key}">Clear</button></section>`;
      case "equipment": return `<div data-f="${f.key}"><label class="f">${esc(f.label)}${req}</label>${help}<select data-in="${f.key}"><option value="">Choose</option>${equipment.map((e) => `<option value="${e.id}" ${ans[f.key] === e.id ? "selected" : ""}>${esc(e.name)}${e.asset_tag ? " (" + esc(e.asset_tag) + ")" : ""}${e.state && e.state !== "ok" ? " · " + esc(e.state.replace(/_/g, " ")) : ""}</option>`).join("")}</select></div>`;
      case "worker": return `<div data-f="${f.key}"><label class="f">${esc(f.label)}${req}</label>${help}<select data-in="${f.key}"><option value="">Choose</option>${staff.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("")}</select></div>`;
      case "hazard_rating": return `<section class="card" data-f="${f.key}">${head}
        <label class="f">Likelihood (1 rare to 5 almost certain)</label><input type="range" min="1" max="5" value="3" data-hl="${f.key}">
        <label class="f">Consequence (1 minor to 5 fatal)</label><input type="range" min="1" max="5" value="3" data-hc="${f.key}"><div id="hb-${f.key}"></div></section>`;
      case "attendees": return `<section class="card" data-f="${f.key}">${head}<div id="att-${f.key}"></div>
        <div class="row"><select data-addatt="${f.key}" class="grow"><option value="">Add a staff member</option>${staff.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("")}</select></div>
        <div class="row" style="margin-top:6px"><input type="text" placeholder="Or a visitor's name" data-addguest="${f.key}" class="grow"><button class="btn small" data-addg="${f.key}">Add</button></div></section>`;
      case "actions": return `<section class="card" data-f="${f.key}">${head}<div id="act-${f.key}"></div><button class="btn small secondary" data-addact="${f.key}">+ Add action</button></section>`;
      default: return "";
    }
  };
  mount(layout({ title: t.name, body: `
    <div class="row wrap"><span class="chip">${esc(t.kind_label)}</span>${ctx.job ? `<span class="chip blue">${esc(ctx.job.title)}</span>` : ""}${ctx.equipment ? `<span class="chip">${esc(ctx.equipment.name)}</span>` : ""}</div>
    ${t.description ? `<p class="muted">${esc(t.description)}</p>` : ""}
    ${t.kind === "permit" ? `<div class="notice">Fill this in and sign. A supervisor then checks it and issues the permit. Don't start until it shows as issued. It is valid for ${t.permit_hours} hours.</div>` : ""}
    ${!ctx.job ? `<label class="f" for="jobsel">Job</label><select id="jobsel"><option value="">No job (company-wide)</option>${jobs.map((j) => `<option value="${j.id}">${esc(j.title)}, ${esc(j.address)}</option>`).join("")}</select>` : ""}
    ${ctx.incidents_since_last ? `<details class="card"><summary class="title">Incidents and near misses since the last talk (${ctx.incidents_since_last.length})</summary>
      ${ctx.incidents_since_last.map((i) => `<div class="small"><b>${fmtDate(i.at, false)}</b> ${esc(i.kind.replace("_", " "))}: ${esc(i.description)}</div>`).join("") || '<div class="muted small">None.</div>'}</details>` : ""}
    <div id="fields">${st.fields.map(fieldHtml).join("")}</div>
    <button class="btn big block" id="send" style="margin-top:12px">${t.kind === "permit" ? "Ask for the permit" : "Submit"}</button>` }), (el) => {
    const visible = () => st.fields.forEach((f) => {
      const box = el.querySelector(`[data-f="${f.key}"]`);
      if (!box || !f.show_if) return;
      const v = ans[f.show_if.key];
      const s = v === true ? "yes" : v === false ? "no" : v == null ? "" : String(v);
      box.hidden = s !== f.show_if.equals;
    });
    el.querySelectorAll("[data-yn]").forEach((b) => b.onclick = () => {
      const k = b.dataset.yn; ans[k] = b.dataset.v;
      el.querySelectorAll(`[data-yn="${k}"]`).forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      el.querySelector(`#no-${k}`).hidden = ans[k] !== "no"; visible();
    });
    el.querySelectorAll("[data-note]").forEach((i) => i.oninput = () => { ans[i.dataset.note + "__note"] = i.value; });
    el.querySelectorAll("[data-in]").forEach((i) => { const h = () => { const k = i.dataset.in; ans[k] = i.type === "checkbox" ? i.checked : i.value; visible(); }; i.oninput = h; i.onchange = h; });
    el.querySelectorAll("[data-ph]").forEach((b) => b.onclick = async (e) => {
      e.preventDefault();
      try {
        const id = await takeAndUpload({ evidence: true }); if (!id) return;
        const k = b.dataset.ph; ans[k] = [...(ans[k] || []), id];
        el.querySelector(`#th-${CSS.escape(k)}`).insertAdjacentHTML("beforeend", '<span class="chip green">Photo added</span>');
      } catch (err) { toast(err.message); }
    });
    el.querySelectorAll("[data-sig]").forEach((c) => { pads[c.dataset.sig] = signaturePad(c); });
    el.querySelectorAll("[data-clr]").forEach((b) => b.onclick = (e) => { e.preventDefault(); pads[b.dataset.clr].clear(); });
    el.querySelectorAll("[data-hl]").forEach((r) => {
      const k = r.dataset.hl, c = el.querySelector(`[data-hc="${k}"]`);
      const upd = () => { ans[k] = { l: Number(r.value), c: Number(c.value) }; const s = ans[k].l * ans[k].c; el.querySelector(`#hb-${k}`).innerHTML = bandChip(s <= 4 ? "low" : s <= 9 ? "medium" : s <= 16 ? "high" : "extreme", "Risk "); };
      r.oninput = upd; c.oninput = upd; upd();
    });
    // attendees
    const drawAtt = (k) => {
      const box = el.querySelector(`#att-${k}`);
      box.innerHTML = attendees[k].map((a, i) => `<div class="card"><div class="row"><b class="grow">${esc(a.name)}</b><button class="btn small ghost" data-rmatt="${k}:${i}">Remove</button></div>
        <canvas class="sigpad" data-attpad="${k}:${i}" aria-label="${esc(a.name)} signs here"></canvas></div>`).join("");
      box.querySelectorAll("[data-attpad]").forEach((c) => { const [kk, i] = c.dataset.attpad.split(":"); attendees[kk][i].pad = signaturePad(c); });
      box.querySelectorAll("[data-rmatt]").forEach((b) => b.onclick = (e) => { e.preventDefault(); const [kk, i] = b.dataset.rmatt.split(":"); attendees[kk].splice(Number(i), 1); drawAtt(kk); });
    };
    el.querySelectorAll("[data-addatt]").forEach((s) => { const k = s.dataset.addatt; attendees[k] = []; s.onchange = () => {
      if (!s.value) return; const st0 = staff.find((x) => String(x.id) === s.value);
      if (!attendees[k].some((a) => a.user_id === st0.id)) attendees[k].push({ user_id: st0.id, name: st0.name }); s.value = ""; drawAtt(k); }; });
    el.querySelectorAll("[data-addg]").forEach((b) => b.onclick = (e) => { e.preventDefault(); const k = b.dataset.addg; const i = el.querySelector(`[data-addguest="${k}"]`);
      if (!i.value.trim()) return; attendees[k].push({ user_id: null, name: i.value.trim() }); i.value = ""; drawAtt(k); });
    // actions
    const drawAct = (k) => {
      el.querySelector(`#act-${k}`).innerHTML = actions[k].map((a, i) => `<div class="card"><input type="text" placeholder="What needs doing" data-at="${k}:${i}" value="${esc(a.title)}">
        <label class="f">Owner</label><select data-ao="${k}:${i}"><option value="">Choose</option>${staff.map((s) => `<option value="${s.id}" ${a.owner_id == s.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select>
        <label class="f">Due date</label><input type="date" data-ad="${k}:${i}" value="${esc(a.due_date || "")}"></div>`).join("");
      el.querySelectorAll(`[data-at^="${k}:"]`).forEach((x) => x.oninput = () => { actions[k][x.dataset.at.split(":")[1]].title = x.value; });
      el.querySelectorAll(`[data-ao^="${k}:"]`).forEach((x) => x.onchange = () => { actions[k][x.dataset.ao.split(":")[1]].owner_id = x.value || null; });
      el.querySelectorAll(`[data-ad^="${k}:"]`).forEach((x) => x.onchange = () => { actions[k][x.dataset.ad.split(":")[1]].due_date = x.value || null; });
    };
    el.querySelectorAll("[data-addact]").forEach((b) => { const k = b.dataset.addact; actions[k] = []; b.onclick = (e) => { e.preventDefault(); actions[k].push({ title: "", owner_id: null, due_date: null }); drawAct(k); }; });
    visible();
    el.querySelector("#send").onclick = async () => {
      const out = { ...ans };
      for (const [k, p] of Object.entries(pads)) { const box = el.querySelector(`[data-f="${k}"]`); out[k] = (!box || !box.hidden) && !p.isEmpty() ? p.toDataURL() : null; }
      for (const [k, list] of Object.entries(attendees)) {
        const unsigned = list.filter((a) => !a.pad || a.pad.isEmpty());
        if (unsigned.length) return toast(`${unsigned[0].name} hasn't signed yet.`);
        out[k] = list.map((a) => ({ user_id: a.user_id, name: a.name, png: a.pad.toDataURL() }));
      }
      for (const [k, list] of Object.entries(actions)) out[k] = list.filter((a) => a.title.trim());
      const jsel = el.querySelector("#jobsel");
      const pos = await getPosition(4000).catch(() => null);
      try {
        const r = await api("/api/forms/submit", { method: "POST", body: { template_id: t.id, version_id: st.version_id,
          job_id: ctx.job ? ctx.job.id : jsel && jsel.value ? Number(jsel.value) : null, equipment_id: ctx.equipment ? ctx.equipment.id : null,
          answers: out, lat: pos && pos.lat, lng: pos && pos.lng } });
        toast(t.kind === "permit" ? "Sent. A supervisor will issue it." : r.flagged.length ? "Saved. Your supervisor has been told about the problem." : "Saved", 5000);
        go(`#/form/${r.id}`);
      } catch (err) { toast(err.message, 7000); }
    };
  });
}, { online: true });

// ---------------------------------------------------------------- view a completed form, permit actions
function answerHtml(r) {
  if (r.type === "heading") return `<h3>${esc(r.label)}</h3>`;
  let v = r.value;
  if (r.type === "yesno") v = `<span class="chip ${v === "yes" ? "green" : v === "no" ? "red" : ""}">${{ yes: "Yes", no: "No", na: "N/A" }[v]}</span>${r.note ? " " + esc(r.note) : ""}`;
  else if (r.type === "tick") v = v ? "Ticked" : "Not ticked";
  else if (r.type === "hazard_rating") v = `${bandChip(v.band)} L${v.l} × C${v.c}`;
  else if (r.type === "attendees") v = esc(v.join(", "));
  else if (r.type === "actions") v = v.map((a) => `${esc(a.title)} <span class="muted small">(${esc(a.owner || "no owner")}${a.due_date ? ", due " + fmtDate(a.due_date, false) : ""})</span>`).join("<br>") || "-";
  else if (r.type === "photo") v = "";
  else v = esc(v);
  return `<div class="card"><div class="muted small">${esc(r.label)}</div><div>${v}</div>${(r.photos || []).length ? `<div class="thumbs">${r.photos.map((p) => `<img src="${esc(p)}" alt="Photo">`).join("")}</div>` : ""}</div>`;
}

route("/form/(\\d+)", async (id) => {
  const d = await api(`/api/forms/submissions/${id}`);
  const p = d.permit;
  mount(layout({ title: `${d.name} F-${d.number}`, body: `
    <div class="row wrap"><span class="chip">${esc(d.kind_label)}</span>${p ? statusChip(p.state) : d.flagged.length ? statusChip("flagged") : statusChip("done")}</div>
    <div class="card kv"><b>By</b><span>${esc(d.user)}, ${fmtDate(d.created_at)}</span><b>Job</b><span>${d.job ? `<a href="#/job/${d.job.id}">${esc(d.job.title)}</a>` : "No job"}</span>
      ${d.equipment ? `<b>Equipment</b><span><a href="#/equipment/${d.equipment.id}">${esc(d.equipment.name)}</a></span>` : ""}
      ${p && p.issued_at ? `<b>Issued by</b><span>${esc(p.issued_by)}, ${fmtDate(p.issued_at)}</span><b>Valid until</b><span>${fmtDate(p.valid_to)}</span>` : ""}
      ${p && p.issue_note ? `<b>Issue note</b><span>${esc(p.issue_note)}</span>` : ""}
      ${p && p.closed_at ? `<b>Closed</b><span>${esc(p.closed_by)}, ${fmtDate(p.closed_at)}. ${esc(p.close_note || "")}</span>` : ""}</div>
    ${d.flagged.length ? `<div class="card amber"><div class="title">Problems reported</div><ul>${d.flagged.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></div>` : ""}
    ${p && p.state === "expired" ? '<div class="card red"><div class="title">This permit has expired</div><p>Stop work. Close it, or ask for a new one.</p></div>' : ""}
    ${d.can && (d.can.issue || d.can.close) ? `<section class="card"><div class="title">${d.can.issue ? "Issue this permit" : "Close this permit"}</div>
      ${d.can.issue ? `<p class="small">Check the answers below and the work area first.</p><label class="f" for="hrs">Valid for (hours)</label><input id="hrs" type="number" value="${p.hours}" min="1" max="72">` : '<p class="small">Say how the area was left, for example isolation removed or fire watch done.</p>'}
      <label class="f" for="pn">Note${d.can.close ? " (needed)" : ""}</label><textarea id="pn" style="min-height:56px"></textarea>
      <div class="f">Sign</div><canvas class="sigpad" id="ppad" aria-label="Sign here"></canvas>
      <button class="btn big block" id="pact" style="margin-top:8px">${d.can.issue ? "Issue permit" : "Close permit"}</button></section>` : ""}
    ${d.can && d.can.cancel ? '<button class="btn ghost block" id="pcan">Cancel this request</button>' : ""}
    ${d.answers.map(answerHtml).join("")}
    ${d.signatures.length ? `<div class="card"><div class="title">Signatures</div><div class="row wrap">${d.signatures.map((g) => `<div><img src="${esc(g.png)}" alt="Signature" style="height:56px;background:#fff"><div class="small">${esc(g.name)}${g.note ? " (" + esc(g.note) + ")" : ""}</div></div>`).join("")}</div></div>` : ""}
    <a class="btn secondary block" href="/api/forms/submissions/${d.id}/pdf" target="_blank" rel="noopener">PDF</a>` }), (el) => {
    const pad = el.querySelector("#ppad") ? signaturePad(el.querySelector("#ppad")) : null;
    const pa = el.querySelector("#pact");
    if (pa) pa.onclick = async () => {
      if (pad.isEmpty()) return toast("Sign first.");
      const body = { note: el.querySelector("#pn").value || null, png: pad.toDataURL(), hours: el.querySelector("#hrs") ? Number(el.querySelector("#hrs").value) : null };
      try { await api(`/api/forms/submissions/${id}/${d.can.issue ? "issue" : "close"}`, { method: "POST", body }); toast(d.can.issue ? "Issued" : "Closed"); go(`#/form/${id}`); }
      catch (e) { toast(e.message, 6000); }
    };
    const pc = el.querySelector("#pcan");
    if (pc) pc.onclick = async () => { try { await api(`/api/forms/submissions/${id}/cancel`, { method: "POST", body: {} }); go(`#/form/${id}`); } catch (e) { toast(e.message); } };
  });
}, { online: true });

route("/permits", async () => {
  const all = query().get("all") === "1";
  const list = await api(`/api/forms/permits?state=${all ? "all" : "open"}`);
  mount(layout({ title: "Permits to work", body: `
    <div class="row wrap"><a class="btn small ${all ? "secondary" : ""}" href="#/permits">Open</a><a class="btn small ${all ? "" : "secondary"}" href="#/permits?all=1">All</a>
      <a class="btn small" href="#/fill">+ Ask for a permit</a></div>
    <div class="list">${list.map((s) => `<a class="card link" href="#/form/${s.id}"><div class="row"><div class="grow"><div class="title">${esc(s.name)} F-${s.number}</div>
      <div class="muted small">${esc(s.user)}${s.job ? " · " + esc(s.job.title) : ""} · ${fmtDate(s.created_at)}${s.permit.valid_to ? " · until " + fmtDate(s.permit.valid_to) : ""}</div></div>${statusChip(s.permit.state)}</div></a>`).join("") || '<div class="muted">No permits.</div>'}</div>` }));
}, { online: true });

route("/forms-done", async () => {
  const qp = query();
  const flagged = qp.get("flagged") === "1";
  const list = await api(`/api/forms/submissions${flagged ? "?flagged=true" : ""}`);
  mount(layout({ title: "Completed forms", body: `
    <div class="row wrap"><a class="btn small ${flagged ? "secondary" : ""}" href="#/forms-done">All</a><a class="btn small ${flagged ? "" : "secondary"}" href="#/forms-done?flagged=1">Problems reported</a></div>
    <div class="list">${list.map((s) => `<a class="card link" href="#/form/${s.id}"><div class="row"><div class="grow"><div class="title">${esc(s.name)} F-${s.number}</div>
      <div class="muted small">${esc(s.user)} · ${s.job ? esc(s.job.title) : "No job"} · ${fmtDate(s.created_at)}</div></div>${s.permit ? statusChip(s.permit.state) : s.flagged.length ? statusChip("flagged") : statusChip("done")}</div></a>`).join("") || '<div class="muted">Nothing yet.</div>'}</div>` }));
}, { online: true });

// ---------------------------------------------------------------- form builder
route("/form-builder", async () => {
  const status = query().get("status") || "published";
  const list = await api(`/api/forms/templates?status=${status === "draft" ? "draft" : "all"}`);
  mount(layout({ title: "Form builder", body: `
    <p class="muted small">Admins build forms. Someone with the "Can approve forms" switch publishes them. Take 5, SWMS and SOGs stay built in.</p>
    <div class="row wrap"><a class="btn small ${status === "draft" ? "secondary" : ""}" href="#/form-builder">All forms</a><a class="btn small ${status === "draft" ? "" : "secondary"}" href="#/form-builder?status=draft">Drafts and approvals</a></div>
    ${isAdmin() ? `<details class="card"><summary class="title">+ New form</summary>
      <label class="f" for="nn">Name</label><input id="nn" type="text">
      <label class="f" for="nk">Kind</label><select id="nk">${Object.entries(KIND_LABEL).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select>
      <label class="f" for="nc">Start from</label><select id="nc"><option value="">Blank</option>${list.map((t) => `<option value="${t.id}">Copy of ${esc(t.name)}</option>`).join("")}</select>
      <button class="btn block" id="mk" style="margin-top:8px">Create draft</button></details>` : ""}
    <div class="list">${list.map((t) => `<a class="card link" href="#/form-builder/${t.id}"><div class="row"><div class="grow"><div class="title">${esc(t.name)}</div>
      <div class="muted small">${esc(t.kind_label)}${t.published ? ` · version ${t.version} · ${t.question_count} questions` : ""}</div></div>
      ${t.draft ? statusChip(t.draft.status === "submitted" ? "awaiting" : "draft") : statusChip("done")}</div></a>`).join("") || '<div class="muted">Nothing here.</div>'}</div>` }), (el) => {
    const mk = el.querySelector("#mk");
    if (mk) mk.onclick = async () => {
      try { const r = await api("/api/forms/templates", { method: "POST", body: { name: el.querySelector("#nn").value, kind: el.querySelector("#nk").value, copy_from: el.querySelector("#nc").value ? Number(el.querySelector("#nc").value) : null } });
        go(`#/form-builder/v/${r.version_id}`); } catch (e) { toast(e.message, 5000); }
    };
  });
}, { online: true });

route("/form-builder/(\\d+)", async (tid) => {
  const [t, meta] = await Promise.all([api(`/api/forms/templates/${tid}`), api("/api/forms/meta")]);
  const adm = isAdmin();
  mount(layout({ title: t.name, body: `
    <div class="row wrap"><span class="chip">${esc(t.kind_label)}</span>${t.published ? `<span class="chip green">Version ${t.version} published</span>` : '<span class="chip amber">Not published</span>'}</div>
    ${t.source ? `<div class="muted small">${esc(t.source)}</div>` : ""}
    <div class="row wrap">${t.version_id ? `<a class="btn small secondary" href="#/form-builder/v/${t.version_id}">Published version</a><a class="btn small secondary" href="#/fill/${t.id}">Fill it in</a>` : ""}
      ${t.draft ? `<a class="btn small" href="#/form-builder/v/${t.draft.id}">${t.draft.status === "submitted" ? "Check and approve" : "Edit draft"} (v${t.draft.version})</a>` : adm && t.published ? '<button class="btn small" id="rev">Change questions</button>' : ""}</div>
    <section class="card"><div class="title">Settings</div>
      <label class="f" for="sn">Name</label><input id="sn" type="text" value="${esc(t.name)}" ${adm ? "" : "disabled"}>
      <label class="f" for="sk">Kind</label><select id="sk" ${adm ? "" : "disabled"}>${Object.entries(meta.kinds).map(([k, l]) => `<option value="${k}" ${k === t.kind ? "selected" : ""}>${l}</option>`).join("")}</select>
      <label class="f" for="sd">Description</label><textarea id="sd" ${adm ? "" : "disabled"}>${esc(t.description)}</textarea>
      <label class="f" for="ss">Repeat</label><select id="ss" ${adm ? "" : "disabled"}>${[["none", "No schedule"], ["daily", "Daily"], ["weekly", "Weekly"]].map(([k, l]) => `<option value="${k}" ${k === t.schedule ? "selected" : ""}>${l}</option>`).join("")}</select>
      <label class="check"><input type="checkbox" id="sh" ${t.on_home ? "checked" : ""} ${adm ? "" : "disabled"}><span class="t">Remind people on the home screen when it's due</span></label>
      ${t.kind === "permit" ? `<label class="f" for="sp">Permit valid for (hours)</label><input id="sp" type="number" value="${t.permit_hours}" ${adm ? "" : "disabled"}>` : ""}
      <div class="f">Jobs of these task types need it</div>${meta.task_types.map((x) => `<label class="check"><input type="checkbox" data-tt="${x.id}" ${t.task_type_ids.includes(x.id) ? "checked" : ""} ${adm ? "" : "disabled"}><span class="t">${esc(x.name)}</span></label>`).join("")}
      <div class="f">Offer it on equipment of these kinds</div>${Object.entries(meta.equipment_kinds).map(([k, l]) => `<label class="check"><input type="checkbox" data-ek="${k}" ${t.equipment_kinds.includes(k) ? "checked" : ""} ${adm ? "" : "disabled"}><span class="t">${esc(l)}</span></label>`).join("")}
      ${adm ? '<button class="btn block" id="save" style="margin-top:8px">Save settings</button>' : ""}</section>
    ${adm ? '<button class="btn ghost block" id="arch">Stop using this form</button>' : ""}` }), (el) => {
    const sv = el.querySelector("#save");
    if (sv) sv.onclick = async () => {
      try {
        await api(`/api/forms/templates/${tid}`, { method: "PUT", body: { name: el.querySelector("#sn").value, kind: el.querySelector("#sk").value, description: el.querySelector("#sd").value,
          schedule: el.querySelector("#ss").value, on_home: el.querySelector("#sh").checked, permit_hours: el.querySelector("#sp") ? Number(el.querySelector("#sp").value) : 8,
          task_type_ids: [...el.querySelectorAll("[data-tt]:checked")].map((x) => Number(x.dataset.tt)), equipment_kinds: [...el.querySelectorAll("[data-ek]:checked")].map((x) => x.dataset.ek) } });
        toast("Saved");
      } catch (e) { toast(e.message, 5000); }
    };
    const rv = el.querySelector("#rev");
    if (rv) rv.onclick = async () => { try { const r = await api(`/api/forms/templates/${tid}/revise`, { method: "POST" }); go(`#/form-builder/v/${r.version_id}`); } catch (e) { toast(e.message); } };
    let armed = false;
    const ar = el.querySelector("#arch");
    if (ar) ar.onclick = async () => { if (!armed) { armed = true; return toast("Tap again to stop using this form. Completed forms are kept."); } await api(`/api/forms/templates/${tid}/archive`, { method: "POST" }); go("#/form-builder"); };
  });
}, { online: true });

route("/form-builder/v/(\\d+)", async (vid) => {
  const [v, meta] = await Promise.all([api(`/api/forms/versions/${vid}`), api("/api/forms/meta")]);
  if (v.can.edit) return builder(v, meta);
  mount(layout({ title: `${v.template.name} v${v.version}`, body: `
    <div class="row wrap">${statusChip(v.status === "submitted" ? "awaiting" : v.status === "published" ? "done" : v.status)}<span class="chip">${esc(v.template.kind_label)}</span></div>
    ${v.change_note ? `<div class="card blue"><div class="title">What changed</div><p>${esc(v.change_note)}</p></div>` : ""}
    ${v.template.source ? `<div class="muted small">${esc(v.template.source)}</div>` : ""}
    ${v.can.approve_blocked ? `<div class="notice">${esc(v.can.approve_blocked)}</div>` : ""}
    <h3>Questions</h3>
    <div class="list">${v.fields.map((f, i) => f.type === "heading" ? `<h3>${esc(f.label)}</h3>` : `<div class="card"><div class="title">${i + 1}. ${esc(f.label)}${f.required ? " *" : ""}</div>
      <div class="muted small">${esc(meta.field_types[f.type])}${f.options ? ": " + esc(f.options.join(", ")) : ""}${f.show_if ? ` · only if "${esc(f.show_if.key)}" is ${esc(f.show_if.equals)}` : ""}
      ${f.on_no && (f.on_no.photo || f.on_no.action || f.on_no.out_of_service) ? " · on No: " + [f.on_no.photo && "photo", f.on_no.action && "action", f.on_no.out_of_service && "out of service"].filter(Boolean).join(", ") : ""}</div>
      ${f.help ? `<div class="small">${esc(f.help)}</div>` : ""}</div>`).join("")}</div>
    ${v.can.approve ? `<section class="card"><div class="title">Publish or send back</div><label class="f" for="dn">Note (needed if sending back)</label><textarea id="dn" style="min-height:56px"></textarea>
      <div class="row" style="margin-top:8px"><button class="btn secondary grow" id="rej">Send back</button><button class="btn grow" id="pub">Publish</button></div></section>` : ""}
    <a class="btn secondary block" href="#/form-builder/${v.template.id}">Form settings</a>` }), (el) => {
    const pub = el.querySelector("#pub");
    if (pub) pub.onclick = async () => { try { await api(`/api/forms/versions/${vid}/approve`, { method: "POST", body: { note: el.querySelector("#dn").value || null } }); toast("Published"); go(`#/form-builder/${v.template.id}`); } catch (e) { toast(e.message, 5000); } };
    const rej = el.querySelector("#rej");
    if (rej) rej.onclick = async () => { try { await api(`/api/forms/versions/${vid}/reject`, { method: "POST", body: { note: el.querySelector("#dn").value } }); toast("Sent back"); go("#/form-builder?status=draft"); } catch (e) { toast(e.message, 5000); } };
  });
}, { online: true });

function builder(v, meta) {
  let fields = v.fields.map((f) => ({ ...f }));
  const typeOpts = (t) => Object.entries(meta.field_types).map(([k, l]) => `<option value="${k}" ${k === t ? "selected" : ""}>${esc(l)}</option>`).join("");
  const draw = () => fields.map((f, i) => {
    const earlier = fields.slice(0, i).filter((x) => x.type !== "heading");
    return `<section class="card" data-i="${i}">
      <div class="row"><b class="grow">${i + 1}.</b><button class="btn small ghost" data-up="${i}" aria-label="Move up">↑</button><button class="btn small ghost" data-down="${i}" aria-label="Move down">↓</button><button class="btn small ghost" data-del="${i}">Remove</button></div>
      <label class="f">Question</label><input type="text" data-k="label" value="${esc(f.label || "")}">
      <label class="f">Answer type</label><select data-k="type">${typeOpts(f.type)}</select>
      ${f.type === "choice" ? `<label class="f">Choices, one per line</label><textarea data-k="options">${esc((f.options || []).join("\n"))}</textarea>` : ""}
      <label class="f">Help text</label><input type="text" data-k="help" value="${esc(f.help || "")}">
      ${f.type !== "heading" ? `<label class="check"><input type="checkbox" data-k="required" ${f.required ? "checked" : ""}><span class="t">Required</span></label>` : ""}
      ${f.type === "yesno" ? `<div class="f">If the answer is No</div>
        <label class="check"><input type="checkbox" data-no="photo" ${f.on_no && f.on_no.photo ? "checked" : ""}><span class="t">Ask for a photo</span></label>
        <label class="check"><input type="checkbox" data-no="action" ${f.on_no && f.on_no.action ? "checked" : ""}><span class="t">Create a corrective action</span></label>
        <label class="check"><input type="checkbox" data-no="out_of_service" ${f.on_no && f.on_no.out_of_service ? "checked" : ""}><span class="t">Take the equipment out of service</span></label>` : ""}
      ${earlier.length ? `<label class="f">Show only if</label><div class="row"><select data-si="key" class="grow"><option value="">Always show</option>${earlier.map((x) => `<option value="${esc(x.key)}" ${f.show_if && f.show_if.key === x.key ? "selected" : ""}>${esc(x.label)}</option>`).join("")}</select>
        <input type="text" data-si="equals" placeholder="equals (yes, no ...)" value="${esc(f.show_if ? f.show_if.equals : "")}" style="max-width:40%"></div>` : ""}
    </section>`;
  }).join("");
  const read = (el) => {
    el.querySelectorAll("[data-i]").forEach((sec) => {
      const f = fields[Number(sec.dataset.i)];
      sec.querySelectorAll("[data-k]").forEach((x) => {
        const k = x.dataset.k;
        if (k === "required") f.required = x.checked;
        else if (k === "options") f.options = x.value.split("\n").map((o) => o.trim()).filter(Boolean);
        else f[k] = x.value;
      });
      if (f.type === "yesno") { f.on_no = {}; sec.querySelectorAll("[data-no]").forEach((x) => { f.on_no[x.dataset.no] = x.checked; }); }
      const sk = sec.querySelector('[data-si="key"]');
      if (sk) f.show_if = sk.value ? { key: sk.value, equals: sec.querySelector('[data-si="equals"]').value.trim().toLowerCase() } : null;
    });
  };
  mount(layout({ title: `Build: ${v.template.name}`, body: `
    ${v.decision_note ? `<div class="card red"><div class="title">Sent back</div><p>${esc(v.decision_note)}</p></div>` : ""}
    <p class="muted small">Draft version ${v.version}. Save as you go, then send it for approval. Published versions are locked.</p>
    ${v.version > 1 ? `<label class="f" for="cn">What changed</label><textarea id="cn" style="min-height:56px">${esc(v.change_note || "")}</textarea>` : ""}
    <div id="qs">${draw()}</div>
    <div class="row wrap"><button class="btn secondary grow" id="add">+ Question</button><button class="btn secondary grow" id="addh">+ Heading</button></div>
    <div class="row" style="margin-top:8px"><button class="btn secondary grow" id="save">Save</button><button class="btn grow" id="sub">Send for approval</button></div>
    <button class="btn ghost block" id="del" style="margin-top:8px">Discard draft</button>` }), (el) => {
    const redraw = () => { el.querySelector("#qs").innerHTML = draw(); wire(); };
    const wire = () => {
      el.querySelectorAll('[data-k="type"]').forEach((s) => s.onchange = () => { read(el); redraw(); });
      el.querySelectorAll("[data-up]").forEach((b) => b.onclick = () => { read(el); const i = Number(b.dataset.up); if (i > 0) [fields[i - 1], fields[i]] = [fields[i], fields[i - 1]]; redraw(); });
      el.querySelectorAll("[data-down]").forEach((b) => b.onclick = () => { read(el); const i = Number(b.dataset.down); if (i < fields.length - 1) [fields[i + 1], fields[i]] = [fields[i], fields[i + 1]]; redraw(); });
      el.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => { read(el); fields.splice(Number(b.dataset.del), 1); redraw(); });
    };
    wire();
    el.querySelector("#add").onclick = () => { read(el); fields.push({ type: "yesno", label: "", required: true, on_no: { photo: true, action: true } }); redraw(); };
    el.querySelector("#addh").onclick = () => { read(el); fields.push({ type: "heading", label: "" }); redraw(); };
    const save = async () => { read(el); const r = await api(`/api/forms/versions/${v.id}`, { method: "PUT", body: { fields, change_note: el.querySelector("#cn") ? el.querySelector("#cn").value : null } }); fields = r.fields.map((f) => ({ ...f })); redraw(); return r; };
    el.querySelector("#save").onclick = async () => { try { await save(); toast("Saved"); } catch (e) { toast(e.message, 6000); } };
    el.querySelector("#sub").onclick = async () => { try { await save(); await api(`/api/forms/versions/${v.id}/submit`, { method: "POST" }); toast("Sent for approval"); go(`#/form-builder/${v.template.id}`); } catch (e) { toast(e.message, 6000); } };
    let armed = false;
    el.querySelector("#del").onclick = async () => { if (!armed) { armed = true; return toast("Tap again to discard this draft."); } try { await api(`/api/forms/versions/${v.id}`, { method: "DELETE" }); go("#/form-builder"); } catch (e) { toast(e.message); } };
  });
}

// ---------------------------------------------------------------- dashboard
route("/dashboard", async () => {
  const range = query().get("range") || "week";
  const d = await api(`/api/dashboard?range=${range}`);
  const h = d.headline;
  const max = Math.max(1, ...d.monthly.map((m) => m.near_miss + m.incident));
  const MON = (k) => new Date(k + "-01T00:00:00").toLocaleDateString("en-AU", { month: "short" });
  const tile = (n, label, url) => `<a class="card link" href="${url}" style="text-align:center"><div style="font-size:28px;font-weight:700">${n}</div><div class="small">${label}</div></a>`;
  const sug = d.suggestions, sugN = sug.accepted + sug.edited + sug.rejected;
  mount(layout({ title: "Dashboard", body: `
    <div class="row wrap">${["week", "month", "all"].map((r) => `<a class="btn small ${r === range ? "" : "secondary"}" href="#/dashboard?range=${r}">${{ week: "This week", month: "This month", all: "All" }[r]}</a>`).join("")}
      ${isAdmin() ? `<a class="btn small ghost" href="/api/dashboard/pdf?range=${range}" target="_blank" rel="noopener">PDF</a>` : ""}</div>
    <div class="grid2" style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
      ${tile(h.jobs_without_swms, "Jobs without a SWMS", "#/dashboard?range=" + range)}${tile(h.overdue, "Overdue items", "#/dashboard?range=" + range)}
      ${tile(h.near_misses_this_month, "Near misses this month", "#/incidents")}${tile(h.open_permits, "Open permits", "#/permits")}</div>
    <h3>Jobs</h3><div class="list">${d.jobs.map((j) => `<a class="card link" href="#/job/${j.id}"><div class="row"><div class="grow"><div class="title">${esc(j.title)}</div><div class="muted small">${esc(j.address || "")}${j.scheduled_start ? " · " + fmtDate(j.scheduled_start) : ""}</div></div>
      <span class="chip ${j.code === "ready" ? "green" : j.code === "no_swms" ? "red" : "amber"}">${esc(j.label)}</span></div></a>`).join("") || '<div class="muted">No jobs in this range.</div>'}</div>
    <h3>Near misses and incidents per month</h3>
    <div class="card"><div style="display:flex;align-items:flex-end;gap:4px;height:120px" role="img" aria-label="Bar chart of near misses and incidents per month">
      ${d.monthly.map((m) => `<div style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;height:100%" title="${MON(m.month)}: ${m.near_miss} near misses, ${m.incident} incidents">
        <div style="background:var(--red);height:${(m.incident / max) * 100}%"></div><div style="background:var(--light-blue);height:${(m.near_miss / max) * 100}%"></div></div>`).join("")}</div>
      <div style="display:flex;gap:4px">${d.monthly.map((m) => `<div class="small muted" style="flex:1;text-align:center">${MON(m.month)[0]}</div>`).join("")}</div>
      <div class="small"><span style="color:var(--blue)">■</span> near misses <span style="color:var(--red)">■</span> incidents. A rising count can mean more people are reporting, not more danger.</div></div>
    <h3>Overdue and due soon</h3><div class="list">${d.due.map((x) => `<a class="card link" href="${x.url}"><div class="row"><div class="grow"><b>${esc(x.kind)}</b> ${esc(x.text)}${x.who ? `<div class="muted small">${esc(x.who)}</div>` : ""}</div>
      <span class="chip ${x.days < 0 ? "red" : "amber"}">${x.days < 0 ? -x.days + " days overdue" : x.days === 0 ? "Today" : x.days + " days"}</span></div></a>`).join("") || '<div class="muted">Nothing due.</div>'}</div>
    <h3>Refreshers due (for planning training)</h3><div class="list">${d.refreshers.map((r) => `<a class="card link" href="#/competency/signoff/${r.signoff_id}"><b>${esc(r.name)}</b>: ${esc(r.item)}<div class="muted small">${esc(r.reason || (r.due ? "due " + fmtDate(r.due, false) : ""))}</div></a>`).join("") || '<div class="muted">None in the next 30 days.</div>'}</div>
    ${d.permits.length ? `<h3>Open permits</h3><div class="list">${d.permits.map((p) => `<a class="card link" href="#/form/${p.id}"><div class="row"><span class="grow">${esc(p.name)} · ${esc(p.who)}</span>${statusChip(p.state)}</div></a>`).join("")}</div>` : ""}
    ${d.flagged_forms.length ? `<h3>Problems reported on forms this week</h3><div class="list">${d.flagged_forms.map((f) => `<a class="card link" href="#/form/${f.id}"><b>${esc(f.name)}</b> · ${esc(f.who)}<div class="muted small">${esc(f.flagged.join("; "))}</div></a>`).join("")}</div>` : ""}
    ${d.photo_overrides.length ? `<h3>Control photos overridden</h3><div class="list">${d.photo_overrides.map((o) => `<a class="card link" href="#/job/${o.job_id}">${esc(o.who)}: ${esc(o.reason)}<div class="muted small">${fmtDate(o.at)}</div></a>`).join("")}</div>` : ""}
    <h3>Library suggestions</h3><div class="card small">${sugN ? `Accepted ${Math.round(100 * sug.accepted / sugN)}%, edited ${Math.round(100 * sug.edited / sugN)}%, rejected ${Math.round(100 * sug.rejected / sugN)}% (${sugN} suggestions). ${sug.added} added by staff.` : "No suggestion records in this range yet."}</div>
    <p class="muted small">All numbers come from records already in the app. Not used to score or rank anyone.</p>` }));
}, { online: true });

