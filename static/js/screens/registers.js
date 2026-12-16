// Equipment register (test and tag, inspections) and the chemical and refrigerant register.
import { api } from "../api.js";
import { go, isSuper, layout, mount, query, route, state } from "../core.js";
import { esc, fmtDate, takeAndUpload, toast } from "../ui.js";

const EQ_STATE = { ok: ["green", "In date"], due_soon: ["amber", "Due soon"], overdue: ["red", "Overdue"], expired: ["red", "Past service life"],
  not_checked: ["amber", "No check recorded"], out_of_service: ["red", "Out of service"], retired: ["", "Retired"] };
const eqChip = (st) => `<span class="chip ${EQ_STATE[st] ? EQ_STATE[st][0] : ""}">${esc(EQ_STATE[st] ? EQ_STATE[st][1] : st)}</span>`;
const today = () => new Date().toLocaleDateString("en-CA", { timeZone: "Australia/Sydney" });

// ---------------------------------------------------------------- equipment
route("/equipment", async () => {
  const filter = query().get("filter") || "all";
  const q = query().get("q") || "";
  const items = await api(`/api/equipment?filter=${filter}&q=${encodeURIComponent(q)}`);
  const tab = (f, l) => `<a class="btn small ${filter === f ? "" : "secondary"}" href="#/equipment?filter=${f}">${l}</a>`;
  mount(layout({ title: "Equipment register", body: `
    <div class="row wrap">${tab("all", "All")}${tab("attention", "Needs attention")}${tab("mine", "Mine")}${isSuper() ? tab("retired", "Retired") : ""}</div>
    <form id="sf" class="row"><input id="q" type="text" placeholder="Search name, tag, serial or location" value="${esc(q)}" class="grow"><button class="btn small">Search</button></form>
    ${isSuper() ? '<a class="btn block" href="#/equipment-edit/new">+ Add equipment</a>' : ""}
    <div class="list">${items.map((e) => `<a class="card link" href="#/equipment/${e.id}"><div class="row"><div class="grow">
      <div class="title">${esc(e.name)}</div><div class="muted small">${esc(e.kind_label)}${e.asset_tag ? " · " + esc(e.asset_tag) : ""}${e.holder ? " · " + esc(e.holder) : ""}${e.location ? " · " + esc(e.location) : ""}</div>
      <div class="muted small">${e.next_due ? `Next ${e.check === "test_tag" ? "test and tag" : "inspection"} ${fmtDate(e.next_due, false)}` : ""}</div></div>${eqChip(e.state)}</div></a>`).join("") || '<div class="muted">Nothing here.</div>'}</div>` }), (el) => {
    el.querySelector("#sf").onsubmit = (ev) => { ev.preventDefault(); go(`#/equipment?filter=${filter}&q=${encodeURIComponent(el.querySelector("#q").value)}`); };
  });
}, { online: true });

route("/equipment/(\\d+)", async (id) => {
  const e = await api(`/api/equipment/${id}`);
  const sup = isSuper();
  const checkName = e.check === "test_tag" ? "test and tag" : "inspection";
  mount(layout({ title: e.name, body: `
    <div class="row wrap">${eqChip(e.state)}<span class="chip">${esc(e.kind_label)}</span></div>
    ${["overdue", "expired", "out_of_service"].includes(e.state) ? '<div class="card red"><div class="title">Don\'t use this</div><p>Tag it out and tell your supervisor.</p></div>' : ""}
    <div class="card kv"><b>Asset tag</b><span>${esc(e.asset_tag || "-")}</span><b>Serial</b><span>${esc(e.serial || "-")}</span>
      <b>Make and model</b><span>${esc(e.make_model || "-")}</span><b>With</b><span>${esc(e.holder || "-")}</span>
      <b>Location</b><span>${esc(e.location || "-")}</span><b>Next ${checkName}</b><span>${e.next_due ? fmtDate(e.next_due, false) : "-"}</span>
      <b>Every</b><span>${e.interval_months} months</span>${e.expires_on ? `<b>Service life ends</b><span>${fmtDate(e.expires_on, false)}</span>` : ""}
      ${e.notes ? `<b>Notes</b><span style="white-space:pre-line">${esc(e.notes)}</span>` : ""}</div>
    ${e.status === "in_service" ? `<a class="btn secondary block" href="#/fill?equipment=${e.id}&kind=${esc(e.kind)}">Pre-start check</a>` : ""}
    ${e.status === "in_service" ? `<details class="card"><summary class="title">Found a fault? Take it out of service</summary>
      <label class="f" for="fault">What is wrong with it?</label><textarea id="fault" style="min-height:64px"></textarea>
      <button class="btn danger block" id="oos" style="margin-top:8px">Take out of service</button></details>` : ""}
    ${sup ? `<details class="card" ${e.state !== "ok" ? "open" : ""}><summary class="title">Record a ${checkName}</summary>
      <label class="f" for="cd">Date</label><input id="cd" type="date" value="${today()}" max="${today()}">
      <div class="f">Result</div><div class="seg"><button type="button" class="low" data-res="pass" aria-pressed="false">Pass</button><button type="button" class="high" data-res="fail" aria-pressed="false">Fail</button></div>
      <label class="f" for="tn">Tested or inspected by</label><input id="tn" type="text" value="${esc(state.me.name)}">
      ${e.check === "test_tag" ? '<label class="f" for="tl">Tester licence or competency</label><input id="tl" type="text"><label class="f" for="tc">Tag colour</label><input id="tc" type="text" placeholder="e.g. red (Dec to Feb)">' : ""}
      <label class="f" for="nd">Next due (leave blank for ${e.interval_months} months)</label><input id="nd" type="date">
      <label class="f" for="cn">Notes</label><textarea id="cn" style="min-height:64px"></textarea>
      <button class="btn secondary block" id="cph" style="margin-top:8px">Photo of the tag</button><div id="cphok"></div>
      <button class="btn block" id="savec" style="margin-top:8px">Save</button></details>
      <div class="row wrap"><a class="btn small secondary" href="#/equipment-edit/${e.id}">Edit details</a>
        ${e.status === "out_of_service" ? '<button class="btn small" id="back">Back in service</button>' : ""}
        ${e.status !== "retired" ? '<button class="btn small ghost" id="retire">Retire</button>' : ""}</div>` : ""}
    <h3>History</h3>
    <div class="list">${e.checks.map((c) => `<div class="card"><div class="row"><div class="grow"><b>${fmtDate(c.checked_on, false)}</b> ${c.kind === "test_tag" ? "Test and tag" : "Inspection"} by ${esc(c.tester)}
      ${c.tag_colour ? `<span class="muted small">· ${esc(c.tag_colour)} tag</span>` : ""}<div class="muted small">${esc(c.notes || "")}</div></div>
      <span class="chip ${c.result === "pass" ? "green" : "red"}">${c.result === "pass" ? "Pass" : "Fail"}</span></div>
      ${c.photo ? `<div class="thumbs"><img src="${esc(c.photo)}" alt="Tag photo"></div>` : ""}</div>`).join("") || '<div class="muted">No checks recorded.</div>'}</div>` }), (el) => {
    const oos = el.querySelector("#oos");
    if (oos) oos.onclick = async () => {
      try { await api(`/api/equipment/${id}/status`, { method: "POST", body: { status: "out_of_service", note: el.querySelector("#fault").value } }); toast("Taken out of service. Your supervisor has been told."); go(`#/equipment/${id}`); }
      catch (err) { toast(err.message); }
    };
    let result = null, photo = null;
    el.querySelectorAll("[data-res]").forEach((b) => b.onclick = () => { result = b.dataset.res; el.querySelectorAll("[data-res]").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); });
    const cph = el.querySelector("#cph");
    if (cph) cph.onclick = async () => { try { photo = await takeAndUpload({ evidence: true }); if (photo) el.querySelector("#cphok").innerHTML = '<span class="chip green">Photo added</span>'; } catch (err) { toast(err.message); } };
    const savec = el.querySelector("#savec");
    if (savec) savec.onclick = async () => {
      if (!result) return toast("Choose pass or fail.");
      const v = (s) => (el.querySelector(s) ? el.querySelector(s).value || null : null);
      try {
        await api(`/api/equipment/${id}/checks`, { method: "POST", body: { kind: e.check, checked_on: v("#cd"), result, tester: v("#tn"),
          tester_licence: v("#tl"), tag_colour: v("#tc"), next_due: v("#nd"), notes: v("#cn"), photo_id: photo } });
        toast(result === "pass" ? "Saved" : "Saved. It is out of service and a repair action was created.", 5000); go(`#/equipment/${id}`);
      } catch (err) { toast(err.message, 5000); }
    };
    const setStatus = (status, note) => api(`/api/equipment/${id}/status`, { method: "POST", body: { status, note } }).then(() => go(`#/equipment/${id}`)).catch((err) => toast(err.message));
    const bk = el.querySelector("#back"); if (bk) bk.onclick = () => setStatus("in_service", "Checked and back in service");
    let armed = false;
    const rt = el.querySelector("#retire"); if (rt) rt.onclick = () => { if (!armed) { armed = true; return toast("Tap Retire again to retire it."); } setStatus("retired", "Retired"); };
  });
}, { online: true });

route("/equipment-edit/(new|\\d+)", async (id) => {
  const [kinds, staff] = await Promise.all([api("/api/equipment/kinds"), api("/api/users/staff")]);
  const e = id === "new" ? { kind: "power_tool" } : await api(`/api/equipment/${id}`);
  const f = (k, label, type = "text") => `<label class="f" for="${k}">${label}</label><input id="${k}" type="${type}" value="${esc(e[k] || "")}">`;
  mount(layout({ title: id === "new" ? "Add equipment" : "Edit equipment", body: `
    ${f("name", "Name")}
    <label class="f" for="kind">Kind</label><select id="kind">${kinds.map((k) => `<option value="${k.key}" ${k.key === e.kind ? "selected" : ""}>${esc(k.label)} (${k.check === "test_tag" ? "test and tag" : "inspection"} every ${k.months} months)</option>`).join("")}</select>
    ${f("asset_tag", "Asset tag")}${f("serial", "Serial number")}${f("make_model", "Make and model")}
    <label class="f" for="assigned_to">With</label><select id="assigned_to"><option value="">Nobody (shared)</option>${staff.map((s) => `<option value="${s.id}" ${s.id === e.assigned_to ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select>
    ${f("location", "Location (ute, workshop)")}
    <label class="f" for="interval_months">Check every (months, blank for the usual)</label><input id="interval_months" type="number" value="${id === "new" ? "" : e.interval_months}">
    ${f("next_due", "Next check due (if you know it)", "date")}${f("expires_on", "End of service life (harnesses, lanyards)", "date")}
    <label class="f" for="notes">Notes</label><textarea id="notes">${esc(e.notes || "")}</textarea>
    <button class="btn big" id="save" style="margin-top:8px">Save</button>` }), (el) => {
    el.querySelector("#save").onclick = async () => {
      const v = (k) => el.querySelector(`#${k}`).value || null;
      const body = { name: v("name"), kind: v("kind"), asset_tag: v("asset_tag"), serial: v("serial"), make_model: v("make_model"),
        assigned_to: v("assigned_to") ? Number(v("assigned_to")) : null, location: v("location"),
        interval_months: v("interval_months") ? Number(v("interval_months")) : null, next_due: v("next_due"), expires_on: v("expires_on"), notes: v("notes") };
      try {
        const r = await api(id === "new" ? "/api/equipment" : `/api/equipment/${id}`, { method: id === "new" ? "POST" : "PUT", body });
        go(`#/equipment/${r.id}`);
      } catch (err) { toast(err.message, 5000); }
    };
  });
}, { online: true });

// ---------------------------------------------------------------- chemicals and refrigerants
const onHand = (c) => (c.quantity < 0 ? "Stock not counted, do a stocktake" : `${c.quantity} ${esc(c.unit)} on hand`);
const KIND = { refrigerant: "Refrigerant", chemical: "Chemical", gas: "Gas" };

route("/chemicals", async () => {
  const q = query().get("q") || "";
  const items = await api(`/api/chemicals?q=${encodeURIComponent(q)}`);
  mount(layout({ title: "Chemicals and refrigerants", body: `
    <form id="sf" class="row"><input id="q" type="text" placeholder="Search" value="${esc(q)}" class="grow"><button class="btn small">Search</button></form>
    ${isSuper() ? '<a class="btn block" href="#/chemical-edit/new">+ Add a chemical or refrigerant</a>' : ""}
    <div class="list">${items.map((c) => `<a class="card link" href="#/chemical/${c.id}"><div class="row"><div class="grow">
      <div class="title">${esc(c.name)}</div><div class="muted small">${KIND[c.kind]}${c.manufacturer ? " · " + esc(c.manufacturer) : ""} · ${onHand(c)}</div>
      ${c.hazards ? `<div class="small">${esc(c.hazards)}</div>` : ""}</div>${c.sds_problem ? '<span class="chip amber">SDS</span>' : '<span class="chip green">SDS</span>'}</div></a>`).join("") || '<div class="muted">Nothing in the register yet.</div>'}</div>` }), (el) => {
    el.querySelector("#sf").onsubmit = (ev) => { ev.preventDefault(); go(`#/chemicals?q=${encodeURIComponent(el.querySelector("#q").value)}`); };
  });
}, { online: true });

route("/chemical/(\\d+)", async (id) => {
  const c = await api(`/api/chemical${"s"}/${id}`);
  const jobs = await api("/api/jobs?scope=week").catch(() => []);
  mount(layout({ title: c.name, body: `
    <div class="row wrap"><span class="chip">${KIND[c.kind]}</span><span class="chip ${c.quantity < 0 ? "amber" : "blue"}">${onHand(c)}</span></div>
    ${c.sds ? `<a class="btn block" href="${esc(c.sds)}" target="_blank" rel="noopener">Open the safety data sheet</a>` : ""}
    ${c.sds_problem ? `<div class="card amber"><div class="title">${esc(c.sds_problem)}</div></div>` : ""}
    <div class="card kv"><b>Manufacturer</b><span>${esc(c.manufacturer || "-")}</span><b>Hazards</b><span>${esc(c.hazards || "-")}</span>
      <b>Handling and PPE</b><span>${esc(c.handling || "-")}</span><b>First aid</b><span>${esc(c.first_aid || "-")}</span>
      <b>Stored</b><span>${esc(c.location || "-")}</span><b>SDS issued</b><span>${c.sds_issued_on ? fmtDate(c.sds_issued_on, false) : "-"}</span></div>
    <details class="card"><summary class="title">Log an amount</summary>
      <div class="f">What happened</div><select id="why"><option value="used">Used or charged</option><option value="recovered">Recovered</option><option value="purchased">Bought</option><option value="returned">Returned</option>${isSuper() ? '<option value="stocktake">Stocktake (enter the total counted)</option>' : ""}</select>
      <label class="f" for="amt">Amount (${esc(c.unit)})</label><input id="amt" type="number" step="0.01" inputmode="decimal">
      <label class="f" for="job">Job</label><select id="job"><option value="">No job</option>${jobs.map((j) => `<option value="${j.id}">${esc(j.title)}, ${esc(j.address)}</option>`).join("")}</select>
      <label class="f" for="mn">Note</label><input id="mn" type="text">
      <button class="btn block" id="log" style="margin-top:8px">Save</button></details>
    ${isSuper() ? `<a class="btn secondary block" href="#/chemical-edit/${c.id}">Edit or replace the SDS</a>` : ""}
    <h3>Recent changes</h3>
    <div class="list">${c.movements.map((m) => `<div class="card"><div class="row"><div class="grow"><b>${m.change > 0 ? "+" : ""}${m.change} ${esc(c.unit)}</b> ${esc(m.reason)}${m.job ? " · " + esc(m.job) : ""}
      <div class="muted small">${esc(m.by)}, ${fmtDate(m.at)}${m.note ? " · " + esc(m.note) : ""}</div></div></div></div>`).join("") || '<div class="muted">None yet.</div>'}</div>` }), (el) => {
    el.querySelector("#log").onclick = async () => {
      const amt = Number(el.querySelector("#amt").value);
      if (!el.querySelector("#amt").value) return toast("Enter the amount.");
      try {
        await api(`/api/chemicals/${id}/movements`, { method: "POST", body: { change: amt, reason: el.querySelector("#why").value,
          job_id: el.querySelector("#job").value ? Number(el.querySelector("#job").value) : null, note: el.querySelector("#mn").value || null } });
        toast("Saved"); go(`#/chemical/${id}`);
      } catch (err) { toast(err.message); }
    };
  });
}, { online: true });

route("/chemical-edit/(new|\\d+)", async (id) => {
  if (!isSuper()) return go("#/chemicals");
  const c = id === "new" ? { kind: "refrigerant", unit: "kg", active: true } : await api(`/api/chemicals/${id}`);
  const f = (k, label, type = "text") => `<label class="f" for="${k}">${label}</label><input id="${k}" type="${type}" value="${esc(c[k] || "")}">`;
  let sds = null;
  mount(layout({ title: id === "new" ? "Add to the register" : "Edit", body: `
    ${f("name", "Name (e.g. R32, coil cleaner brand)")}
    <label class="f" for="kind">Kind</label><select id="kind">${Object.entries(KIND).map(([k, l]) => `<option value="${k}" ${k === c.kind ? "selected" : ""}>${l}</option>`).join("")}</select>
    ${f("manufacturer", "Manufacturer or supplier")}
    <label class="f" for="hazards">Hazards</label><textarea id="hazards" style="min-height:64px" placeholder="e.g. flammable (A2L), corrosive">${esc(c.hazards || "")}</textarea>
    <label class="f" for="handling">Handling and PPE</label><textarea id="handling" style="min-height:64px">${esc(c.handling || "")}</textarea>
    <label class="f" for="first_aid">First aid</label><textarea id="first_aid" style="min-height:64px">${esc(c.first_aid || "")}</textarea>
    ${f("unit", "Unit (kg, L, bottles)")}${f("location", "Where it is stored")}
    <div class="f">Safety data sheet (PDF)</div><input id="sdsfile" type="file" accept="application/pdf">
    <div id="sdsok" class="muted small">${c.sds ? "An SDS is on file. Choose a file to replace it." : "No SDS yet."}</div>
    ${f("sds_issued_on", "SDS issue date", "date")}
    <label class="check"><input type="checkbox" id="active" ${c.active ? "checked" : ""}><span class="t">Still in use</span></label>
    <button class="btn big" id="save" style="margin-top:8px">Save</button>` }), (el) => {
    el.querySelector("#sdsfile").onchange = async (ev) => {
      const file = ev.target.files[0]; if (!file) return;
      const fd = new FormData(); fd.append("file", file);
      try { sds = (await api("/api/uploads/document", { method: "POST", form: fd })).id; el.querySelector("#sdsok").textContent = "SDS uploaded."; }
      catch (err) { toast(err.message); }
    };
    el.querySelector("#save").onclick = async () => {
      const v = (k) => el.querySelector(`#${k}`).value || null;
      const body = { name: v("name"), kind: v("kind"), manufacturer: v("manufacturer"), hazards: v("hazards"), handling: v("handling"),
        first_aid: v("first_aid"), unit: v("unit") || "kg", location: v("location"), sds_issued_on: v("sds_issued_on"),
        sds_file_id: sds, active: el.querySelector("#active").checked };
      try {
        const r = await api(id === "new" ? "/api/chemicals" : `/api/chemicals/${id}`, { method: id === "new" ? "POST" : "PUT", body });
        go(`#/chemical/${r.id}`);
      } catch (err) { toast(err.message, 5000); }
    };
  });
}, { online: true });
