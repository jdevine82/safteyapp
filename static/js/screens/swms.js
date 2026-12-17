// SWMS: list, new, builder (one step per card on a phone), read view with approval, and revisions.
import { api } from "../api.js";
import { go, isSuper, layout, mount, query, route, state } from "../core.js";
import { band, bandChip, esc, fmtDate, justifiedAfter, takeAndUpload, toast, uuid } from "../ui.js";
import { roofReadHtml } from "./roof.js";

const roofChip = (v) => {
  const n = v.problems.filter((p) => p.startsWith("Working at heights")).length;
  return n ? `<span class="chip amber">${n} to do</span>` : '<span class="chip green">Done</span>';
};

const LEVELS = ["eliminate", "substitute", "isolate", "engineer", "administrative", "ppe"];
const LEVEL_LABEL = { eliminate: "Remove the hazard", substitute: "Substitute", isolate: "Isolate", engineer: "Engineering / equipment", administrative: "Procedure / behaviour", ppe: "PPE" };
const STATUS = { draft: ["amber", "Draft"], submitted: ["amber", "Waiting for approval"], approved: ["green", "Approved"], superseded: ["", "Superseded"] };
const statusChip = (s) => `<span class="chip ${STATUS[s] ? STATUS[s][0] : ""}">${esc(STATUS[s] ? STATUS[s][1] : s)}</span>`;
const CL_NAMES = { licences: "Licences and competencies", sds: "Safety data sheets", plant: "Plant and equipment", training: "Training", permits: "Permits", ppe: "PPE" };

let cfg = null, lib = null;
export const swmsCfg = () => cfg;
export async function loadCfg() {
  if (!cfg) cfg = await api("/api/swms-config");
  if (!lib) lib = await api("/api/library");
  return cfg;
}

// ---------------------------------------------------------------- list
route("/swms", async () => {
  const status = query().get("status") || (isSuper() ? "" : "approved");
  const q = query().get("q") || "";
  const items = await api(`/api/swms?status=${encodeURIComponent(status)}&q=${encodeURIComponent(q)}`);
  const tab = (s, l) => `<a class="btn small ${status === s ? "" : "secondary"}" href="#/swms?status=${s}">${l}</a>`;
  mount(layout({ title: "SWMS", body: `
    <div class="row wrap">${tab("", "All")}${tab("approved", "Approved")}${isSuper() ? tab("draft", "Drafts") + tab("submitted", "To approve") + tab("review", "Review due") : ""}</div>
    <form id="sf" class="row"><input id="q" type="text" placeholder="Search by task, title or number" value="${esc(q)}" class="grow"><button class="btn small">Search</button></form>
    ${isSuper() ? '<a class="btn block" href="#/swms-new">+ New SWMS</a>' : ""}
    <div class="list">${items.map((s) => `<a class="card link" href="#/swms/v/${s.pending && isSuper() ? s.pending.version_id : s.id}">
      <div class="row"><div class="grow"><div class="title">${esc(s.title)}</div>
      <div class="muted small">${esc(s.number)} v${s.version}${s.task_type ? " · " + esc(s.task_type) : ""} · used on ${s.used_on_jobs} job${s.used_on_jobs === 1 ? "" : "s"}</div>
      ${s.review_flag ? `<div class="small" style="color:var(--amber);font-weight:600">Review: ${esc(s.review_flag)}</div>` : ""}</div>
      ${s.pending ? statusChip(s.pending.status) : statusChip(s.status)}</div></a>`).join("") || '<div class="muted">No SWMS found.</div>'}</div>` }), (el) => {
    el.querySelector("#sf").onsubmit = (e) => { e.preventDefault(); go(`#/swms?status=${status}&q=${encodeURIComponent(el.querySelector("#q").value)}`); };
  });
}, { online: true });

// ---------------------------------------------------------------- new
route("/swms-new", async () => {
  await loadCfg();
  const jobId = query().get("job");
  const job = jobId ? await api(`/api/jobs/${jobId}`) : null;
  const tt = job && job.task_type ? job.task_type.id : "";
  const past = await api(`/api/swms?status=approved${tt ? "&task_type_id=" + tt : ""}`);
  mount(layout({ title: "New SWMS", body: `
    ${job ? `<div class="card"><div class="title">For job: ${esc(job.title)}</div><div class="muted">${esc(job.address)}</div></div>` : ""}
    <label class="f" for="t">Title</label><input id="t" type="text" value="${esc(job ? (job.task_type ? job.task_type.name : job.title) + (job.address ? ", " + job.address.split(",")[0] : "") : "")}">
    <label class="f" for="tt">Task type</label><select id="tt"><option value="">Not in the list</option>${lib.task_types.map((t) => `<option value="${t.id}" ${String(t.id) === String(tt) ? "selected" : ""}>${esc(t.name)}${t.high_risk ? " (high-risk)" : ""}</option>`).join("")}</select>
    <h3>Start from</h3>
    <div class="list">
      <label class="check on"><input type="radio" name="src" value="library" checked><span><span class="t">The library for this task</span><span class="s">Usual hazards and required controls filled in</span></span></label>
      ${past.map((p) => `<label class="check"><input type="radio" name="src" value="copy:${p.swms_id}"><span><span class="t">Copy ${esc(p.number)}: ${esc(p.title)}</span><span class="s">Used on ${p.used_on_jobs} job${p.used_on_jobs === 1 ? "" : "s"}. Every step must be reviewed again.</span></span></label>`).join("")}
      <label class="check"><input type="radio" name="src" value="blank"><span class="t">Blank</span></label>
    </div>
    <div class="notice">Nothing in a draft is trusted until you have read every step and ticked Reviewed.</div>
    <button class="btn big" id="go">Create draft</button>` }), (el) => {
    el.querySelectorAll("input[name=src]").forEach((r) => r.onchange = () => el.querySelectorAll(".check").forEach((c) => c.classList.toggle("on", c.querySelector("input").checked)));
    el.querySelector("#go").onclick = async () => {
      const src = el.querySelector("input[name=src]:checked").value;
      const body = { title: el.querySelector("#t").value, job_id: jobId ? Number(jobId) : null,
        task_type_id: el.querySelector("#tt").value && src !== "blank" ? Number(el.querySelector("#tt").value) : null };
      if (src === "blank" && el.querySelector("#tt").value) body.task_type_id = null;
      if (src.startsWith("copy:")) body.copy_from_swms_id = Number(src.slice(5));
      try {
        const v = await api("/api/swms", { method: "POST", body });
        if (src === "blank" && el.querySelector("#tt").value) await api(`/api/swms/versions/${v.id}`, { method: "PUT", body: { task_type_id: Number(el.querySelector("#tt").value) } });
        go(`#/swms/v/${v.id}`);
      } catch (e) { toast(e.message, 5000); }
    };
  });
}, { online: true });

route("/swms/(\\d+)", async (id) => {
  const v = await api(`/api/swms/${id}`);
  const job = query().get("job");
  go(`#/swms/v/${v.id}${job ? "?job=" + job : ""}`);
}, { online: true });

// ---------------------------------------------------------------- builder state and autosave
let D = null, saveTimer = null, saving = null;
export const draft = () => D;
export async function loadDraft(vid) {
  await loadCfg();
  if (!D || String(D.id) !== String(vid)) D = await api(`/api/swms/versions/${vid}`);
  return D;
}
export function scheduleSave(delay = 700) {
  clearTimeout(saveTimer);
  const ind = document.getElementById("savestate");
  if (ind) ind.textContent = "Saving…";
  saveTimer = setTimeout(saveNow, delay);
}
export async function saveNow() {
  clearTimeout(saveTimer);
  if (!D || !D.can.edit) return;
  const body = { title: D.title, site: D.site, principal_contractor: D.principal_contractor, job_task: D.job_task,
    checklists: D.checklists, high_risk_categories: D.high_risk_categories, site_factors: D.site_factors,
    consulted: D.consulted, steps: D.steps };
  if (D.roof) body.roof = D.roof;
  saving = api(`/api/swms/versions/${D.id}`, { method: "PUT", body }).then((r) => {
    D.problems = r.problems;
    D.roof_needs_review = r.roof_needs_review;
    if (!r.roof) D.roof = null;
    else if (!D.roof) D.roof = r.roof;
    else {
      // fields the server works out; never overwrite what the person is typing
      for (const k of ["urls", "gear_detail", "review", "harness", "asbestos_check"]) D.roof[k] = r.roof[k];
      D.roof.rescue.rescuer = r.roof.rescue.rescuer; D.roof.rescue.rescuer_current = r.roof.rescue.rescuer_current;
      r.roof.anchors.forEach((a) => { const mine = D.roof.anchors.find((x) => x.key === a.key); if (mine) mine.other_approval = a.other_approval; });
    }
    r.steps.forEach((s, i) => { if (D.steps[i]) D.steps[i].changed = s.changed; });
    const ind = document.getElementById("savestate");
    if (ind) ind.textContent = "Saved";
    window.dispatchEvent(new CustomEvent("swms:saved"));
  }).catch((e) => { toast("Not saved: " + e.message, 6000); const ind = document.getElementById("savestate"); if (ind) ind.textContent = "Not saved"; });
  await saving;
  saving = null;
}
window.addEventListener("hashchange", () => { if (saveTimer) saveNow(); });

export const saveState = () => `<span id="savestate" class="muted small">Saved</span>`;

// ---------------------------------------------------------------- version: builder overview or read view
route("/swms/v/(\\d+)", async (vid) => {
  D = null;
  const v = await loadDraft(vid);
  if (v.can.edit) return overview(v);
  return readView(v);
}, { online: true });

function revisionBanner(v) {
  if (!v.revision) return "";
  return `<div class="card amber"><div class="title">Revision of version ${v.revision.based_on_version}: ${esc(v.revision.reason_label)}</div>
    <p>${esc(v.revision.note || "")}</p>${v.revision.photos.length ? `<div class="thumbs">${v.revision.photos.map((p) => `<img src="${esc(p)}" alt="Revision photo">`).join("")}</div>` : ""}
    <div class="muted small">Changed and added steps are marked in blue. Workers see changed steps as on hold until this is approved.</div></div>`;
}

function overview(v) {
  const done = v.steps.filter((s) => s.reviewed).length;
  const jobQ = query().get("job");
  mount(layout({ title: `${v.number} v${v.version}`, body: `
    <div class="row">${statusChip(v.status)}<div class="grow"></div>${saveState()}</div>
    ${v.decision_note ? `<div class="card red"><div class="title">Sent back by the approver</div><p>${esc(v.decision_note)}</p></div>` : ""}
    ${revisionBanner(v)}
    <label class="f" for="title">Title</label><input id="title" type="text" value="${esc(v.title)}">
    <div class="list">
      <a class="card link" href="#/swms/v/${v.id}/details"><div class="title">1. Job details and checklists</div>
        <div class="muted small">${esc(v.site || "Site not set")} · ${v.high_risk_categories.length} high-risk categor${v.high_risk_categories.length === 1 ? "y" : "ies"}</div></a>
      <a class="card link" href="#/swms/v/${v.id}/factors"><div class="title">2. Site-specific factors</div>
        <div class="muted small">${cfg.site_factors.filter((f) => (v.site_factors[f.key] || "").trim()).length} of ${cfg.site_factors.length} filled in</div></a>
      <div class="card"><div class="row"><div class="title grow">3. Job steps</div><span class="chip ${done === v.steps.length && v.steps.length ? "green" : "amber"}">${done} of ${v.steps.length} reviewed</span></div>
        <div class="list" style="margin-top:8px">${v.steps.map((s, i) => `<a class="card link ${s.changed ? "changed" : ""}" href="#/swms/v/${v.id}/step/${i}">
          <div class="row"><div class="grow"><b>${i + 1}. ${esc(s.activity || "Unnamed step")}</b>
          <div class="muted small">${s.hazards.length} hazard${s.hazards.length === 1 ? "" : "s"}${s.high_risk ? " · high-risk work" : ""}${s.changed ? " · changed" : ""}</div></div>
          ${s.reviewed ? '<span class="chip green">Reviewed</span>' : '<span class="chip amber">To review</span>'}</div></a>`).join("")}</div>
        <button class="btn dashed" id="addstep" style="margin-top:8px">+ Add a step</button></div>
      ${v.roof ? `<a class="card link" href="#/swms/v/${v.id}/roof"><div class="row"><div class="title grow">Working at heights</div>${roofChip(v)}</div>
        <div class="muted small">Roof details and plan, fall prevention and anchors${v.roof.harness ? ", rescue plan" : ""}</div></a>` : ""}
      <a class="card link" href="#/swms/v/${v.id}/consult"><div class="title">4. Consultation</div>
        <div class="muted small">${v.consulted.length ? esc(v.consulted.map((c) => c.name).join(", ")) : "Nobody recorded yet"}</div></a>
    </div>
    ${v.problems.length ? `<div class="card amber"><div class="title">Before you can submit (${v.problems.length})</div><ul class="problems">${v.problems.slice(0, 12).map((p) => `<li>${esc(p)}</li>`).join("")}</ul>${v.problems.length > 12 ? `<div class="muted small">and ${v.problems.length - 12} more</div>` : ""}</div>`
      : '<div class="card green"><div class="title">Ready to submit</div><p>Every step has been reviewed and the required fields are filled in.</p></div>'}
    <button class="btn big" id="submit" ${v.problems.length ? "disabled" : ""}>Submit for approval</button>
    <div class="row"><a class="btn secondary grow" href="/api/swms/versions/${v.id}/pdf" target="_blank" rel="noopener">Preview PDF</a>
      <button class="btn ghost grow" id="discard">Discard draft</button></div>
    ${jobQ ? `<a class="btn ghost block" href="#/job/${jobQ}">Back to the job</a>` : ""}` }), (el) => {
    el.querySelector("#title").addEventListener("input", (e) => { D.title = e.target.value; scheduleSave(); });
    el.querySelector("#addstep").onclick = async () => {
      D.steps.push({ key: uuid(), activity: "", high_risk: false, reviewed: false, changed: true, source: "new", hazards: [] });
      await saveNow();
      go(`#/swms/v/${v.id}/step/${D.steps.length - 1}`);
    };
    el.querySelector("#submit").onclick = async () => {
      await saveNow();
      try { await api(`/api/swms/versions/${v.id}/submit`, { method: "POST" }); D = null; toast("Sent for approval"); go(`#/swms/v/${v.id}`); }
      catch (e) { toast(e.message, 6000); D = null; go(`#/swms/v/${v.id}`); }
    };
    let armed = false;
    el.querySelector("#discard").onclick = async () => {
      if (!armed) { armed = true; return toast("Tap Discard draft again to delete this draft."); }
      await api(`/api/swms/versions/${v.id}`, { method: "DELETE" }); D = null; go("#/swms");
    };
  });
}

// ---------------------------------------------------------------- details and checklists
route("/swms/v/(\\d+)/details", async (vid) => {
  const v = await loadDraft(vid);
  if (!v.can.edit) return go(`#/swms/v/${vid}`);
  const opts = cfg.swms_checklist_options;
  const chips = (k) => {
    const all = [...new Set([...(opts[k] || []), ...(v.checklists[k] || [])])];
    return `<div class="chips" data-cl="${k}">${all.map((x) => `<button type="button" aria-pressed="${(v.checklists[k] || []).includes(x)}" data-v="${esc(x)}">${esc(x)}</button>`).join("")}</div>
      <div class="row" style="margin-top:6px"><input type="text" placeholder="Add another" data-add="${k}" class="grow"><button class="btn small" data-addbtn="${k}">Add</button></div>`;
  };
  mount(layout({ title: "Job details", body: `<div class="row"><div class="grow"></div>${saveState()}</div>
    <label class="f" for="site">Project or site</label><input id="site" type="text" value="${esc(v.site)}">
    <label class="f" for="pc">Principal contractor</label><input id="pc" type="text" value="${esc(v.principal_contractor)}">
    <label class="f" for="jt">Job task</label><textarea id="jt">${esc(v.job_task)}</textarea>
    <h3>High-risk construction work</h3>
    <div class="list">${cfg.high_risk_categories.map((c) => `<label class="check ${v.high_risk_categories.includes(c) ? "on" : ""}"><input type="checkbox" data-hr="${esc(c)}" ${v.high_risk_categories.includes(c) ? "checked" : ""}><span class="t">${esc(c)}</span></label>`).join("")}</div>
    ${Object.keys(CL_NAMES).map((k) => `<h3>${CL_NAMES[k]}</h3>${chips(k)}`).join("")}
    <a class="btn big" href="#/swms/v/${vid}" style="margin-top:12px">Done</a>` }), (el) => {
    const bind = (sel, key) => el.querySelector(sel).addEventListener("input", (e) => { D[key] = e.target.value; scheduleSave(); });
    bind("#site", "site"); bind("#pc", "principal_contractor"); bind("#jt", "job_task");
    el.querySelectorAll("[data-hr]").forEach((cb) => cb.onchange = () => {
      const c = cb.dataset.hr;
      D.high_risk_categories = cb.checked ? [...D.high_risk_categories, c] : D.high_risk_categories.filter((x) => x !== c);
      cb.closest(".check").classList.toggle("on", cb.checked); scheduleSave();
    });
    el.querySelectorAll("[data-cl] button").forEach((b) => b.onclick = () => {
      const k = b.parentElement.dataset.cl, val = b.dataset.v;
      const on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      D.checklists[k] = on ? [...(D.checklists[k] || []), val] : (D.checklists[k] || []).filter((x) => x !== val);
      scheduleSave();
    });
    el.querySelectorAll("[data-addbtn]").forEach((b) => b.onclick = async () => {
      const k = b.dataset.addbtn, inp = el.querySelector(`[data-add="${k}"]`), val = inp.value.trim();
      if (!val) return;
      D.checklists[k] = [...(D.checklists[k] || []), val];
      await saveNow(); go(`#/swms/v/${vid}/details`);
    });
  });
}, { online: true });

route("/swms/v/(\\d+)/factors", async (vid) => {
  const v = await loadDraft(vid);
  if (!v.can.edit) return go(`#/swms/v/${vid}`);
  mount(layout({ title: "Site-specific factors", body: `<div class="row"><div class="grow"></div>${saveState()}</div>
    <p class="muted">Every SWMS must account for the conditions at this site.</p>
    ${cfg.site_factors.map((f) => `<label class="f" for="sf-${f.key}">${esc(f.label)}</label><textarea id="sf-${f.key}" data-sf="${f.key}" style="min-height:64px">${esc(v.site_factors[f.key] || "")}</textarea>`).join("")}
    <a class="btn big" href="#/swms/v/${vid}" style="margin-top:12px">Done</a>` }), (el) => {
    el.querySelectorAll("[data-sf]").forEach((t) => t.addEventListener("input", () => { D.site_factors[t.dataset.sf] = t.value; scheduleSave(); }));
  });
}, { online: true });

route("/swms/v/(\\d+)/consult", async (vid) => {
  const v = await loadDraft(vid);
  if (!v.can.edit) return go(`#/swms/v/${vid}`);
  const staff = await api("/api/users/staff");
  mount(layout({ title: "Consultation", body: `
    <p class="muted">Record the workers you consulted when preparing this SWMS, and what they said.</p>
    <div class="list">${v.consulted.map((c, i) => `<div class="card"><div class="row"><div class="grow"><b>${esc(c.name)}</b> <span class="muted small">${esc(c.when || "")}</span><div>${esc(c.comment || "")}</div></div>
      <button class="btn small ghost" data-rm="${i}">Remove</button></div></div>`).join("") || '<div class="muted">Nobody recorded yet.</div>'}</div>
    <div class="card"><label class="f" for="who">Who</label><select id="who"><option value="">Pick a person…</option>${staff.map((s) => `<option>${esc(s.name)}</option>`).join("")}</select>
      <input id="other" type="text" placeholder="Or type a name (e.g. a subcontractor)" style="margin-top:6px">
      <label class="f" for="cm">Comments or changes they asked for</label><textarea id="cm" style="min-height:64px"></textarea>
      <button class="btn block" id="add" style="margin-top:8px">Add</button></div>
    <a class="btn big" href="#/swms/v/${vid}">Done</a>` }), (el) => {
    el.querySelector("#add").onclick = async () => {
      const name = el.querySelector("#other").value.trim() || el.querySelector("#who").value;
      if (!name) return toast("Pick or type a name.");
      D.consulted.push({ name, when: new Date().toLocaleDateString("en-AU", { day: "numeric", month: "short", year: "numeric" }), comment: el.querySelector("#cm").value });
      await saveNow(); go(`#/swms/v/${vid}/consult`);
    };
    el.querySelectorAll("[data-rm]").forEach((b) => b.onclick = async () => { D.consulted.splice(Number(b.dataset.rm), 1); await saveNow(); go(`#/swms/v/${vid}/consult`); });
  });
}, { online: true });

// ---------------------------------------------------------------- one step per card
const dismissed = new Set();
const openHz = new Set(); // which hazard cards are open, by step key and index

function sliderHtml(id, label, value, levels, kind) {
  const desc = levels.map((x, i) => {
    const txt = kind === "l" ? `${x.letter} ${x.label}: ${x.text}` : `${i + 1} ${x.label}: ${x.people}. ${x.business}`;
    return `<div class="${i + 1 === value ? "on" : ""}" data-lv="${i + 1}">${esc(txt)}</div>`;
  }).join("");
  return `<div class="slider"><div class="lab"><span>${label}</span><span data-out="${id}">${kind === "l" ? levels[value - 1].letter + " " : value + " "}${esc(levels[value - 1].label)}</span></div>
    <input type="range" min="1" max="5" step="1" value="${value}" id="${id}" aria-label="${label}">
    <details><summary class="muted small">What the levels mean</summary><div class="levels-desc" data-desc="${id}">${desc}</div></details></div>`;
}

function trackHtml(before, after, m) {
  const pos = (s) => Math.min(98, Math.max(2, (s / 25) * 100));
  return `<div class="trackwrap"><div class="marker" style="left:${pos(before)}%">Before</div><div class="marker after" style="left:${pos(after)}%;top:22px">After</div>
    <div class="track"><span class="t-low" style="flex:${m.bands.low_max}"></span><span class="t-medium" style="flex:${m.bands.medium_max - m.bands.low_max}"></span>
    <span class="t-high" style="flex:${m.bands.high_max - m.bands.medium_max}"></span><span class="t-extreme" style="flex:${25 - m.bands.high_max}"></span></div></div>`;
}

function rate(h) {
  const m = cfg.risk_matrix, eff = cfg.control_effects;
  const ctl = h.controls.map((c) => ({ ...c, effect: c.control_id ? (libControl(c.control_id) || {}).effect || c.effect : "none" }));
  const [jl, jc] = justifiedAfter(h.likelihood_before, h.consequence_before, ctl, eff);
  const before = band(h.likelihood_before, h.consequence_before, m), after = band(h.likelihood_after, h.consequence_after, m);
  const reasons = [];
  if (h.likelihood_after * h.consequence_after < jl * jc) reasons.push("You set the after rating lower than the ticked controls justify.");
  const BI = ["low", "medium", "high", "extreme"];
  if (BI.indexOf(after) > BI.indexOf(m.max_after_without_reason || "medium")) reasons.push(`The risk is still ${after} after controls. The approver will see your reason.`);
  const strong = h.controls.some((c) => ["eliminate", "substitute", "isolate"].includes(c.level));
  return { before, after, jl, jc, reasons, needsStronger: BI.indexOf(before) >= 2 && !strong };
}
const libHazard = (id) => lib.hazards.find((x) => x.id === id);
const libControl = (id) => { for (const h of lib.hazards) for (const c of h.controls) if (c.id === id) return c; return null; };

route("/swms/v/(\\d+)/step/(\\d+)", async (vid, idx) => {
  const v = await loadDraft(vid);
  if (!v.can.edit) return go(`#/swms/v/${vid}`);
  renderStep(Number(idx));
}, { online: true });

function renderStep(i) {
  const v = D, s = v.steps[i];
  if (!s) return go(`#/swms/v/${v.id}`);
  const m = cfg.risk_matrix;
  const required = new Set(v.required.map((r) => r.hazard_id));
  const requiredCtl = new Set(v.required.flatMap((r) => r.controls.map((c) => c.id)));
  const sup = isSuper();
  const hz = s.hazards.map((h, hi) => {
    const r = rate(h);
    const L = libHazard(h.hazard_id);
    const libCtls = L ? L.controls : [];
    const ticked = new Set(h.controls.filter((c) => c.control_id).map((c) => c.control_id));
    const levelRows = LEVELS.map((lv) => {
      const libs = libCtls.filter((c) => c.level === lv);
      const mine = h.controls.filter((c) => c.level === lv);
      const custom = mine.filter((c) => !c.control_id);
      const count = mine.length;
      const ctlRow = (c, isLib) => {
        const on = isLib ? ticked.has(c.id) : true;
        const cur = isLib ? h.controls.find((x) => x.control_id === c.id) : c;
        const isReq = isLib && requiredCtl.has(c.id);
        return `<label class="check ${on ? "on" : ""}"><input type="checkbox" ${on ? "checked" : ""} ${isReq && on ? "disabled" : ""} data-h="${hi}" ${isLib ? `data-lib="${c.id}"` : `data-ck="${esc(c.key)}"`}>
          <span><span class="t">${esc(c.text)}</span><span class="s">${[isReq ? "Required by the rules" : "", c.unchecked || (!isLib) ? "Not from the checked library" : "", (isLib ? c.photo_required : c.photo_required) ? "Photo required" : "",
            (isLib ? c.effect : "") === "consequence" ? "Lowers the consequence" : ""].filter(Boolean).join(" · ")}</span></span></label>
          ${on && cur ? `<div style="margin:0 0 6px 38px" class="list">
            <input type="text" placeholder="How it will be put in place (optional)" value="${esc(cur.implement || "")}" data-impl="${esc(cur.key)}" data-h="${hi}">
            ${sup ? `<div class="row wrap small"><label class="row"><input type="checkbox" data-photo="${esc(cur.key)}" data-h="${hi}" ${cur.photo_required ? "checked" : ""} style="width:22px;height:22px"> Photo required</label>
              ${cur.photo_required ? `<select data-timing="${esc(cur.key)}" data-h="${hi}" style="max-width:220px"><option value="before_start" ${cur.photo_timing === "before_start" ? "selected" : ""}>Before the job starts</option><option value="before_step" ${cur.photo_timing === "before_step" ? "selected" : ""}>Before this step</option><option value="during" ${cur.photo_timing === "during" ? "selected" : ""}>Any time during the job</option></select>` : ""}</div>` : ""}</div>` : ""}`;
      };
      return `<details class="levelrow" ${count ? "open" : ""}><summary><span class="grow">${LEVEL_LABEL[lv]}</span><span class="chip ${count ? "blue" : ""}">${count} ticked${libs.length ? ` of ${libs.length + custom.length}` : ""}</span></summary>
        <div class="inner">${libs.map((c) => ctlRow(c, true)).join("")}${custom.map((c) => ctlRow(c, false)).join("")}
        ${!libs.length && !custom.length ? '<div class="muted small">No library controls at this level.</div>' : ""}</div></details>`;
    }).join("");
    const strongOffer = r.needsStronger && !dismissed.has(`${s.key}:${hi}`) ? (() => {
      const opts = libCtls.filter((c) => ["eliminate", "substitute", "isolate"].includes(c.level) && !ticked.has(c.id));
      if (!opts.length) return "";
      return `<div class="card amber"><div class="title">Add a stronger control?</div><p>This hazard is ${r.before} before controls and has no remove, substitute or isolate control ticked. A sign or PPE alone can't take a high risk to low.</p>
        <div class="list">${opts.map((c) => `<div class="row"><span class="grow">${esc(c.text)}</span><button class="btn small" data-strong="${c.id}" data-h="${hi}">Add</button></div>`).join("")}</div>
        <button class="btn small ghost" data-dismiss="${hi}">Not this time</button></div>`;
    })() : "";
    const ok = h.controls.length && h.responsible.trim() && h.monitor.trim() && (!r.reasons.length || (h.after_reason || "").trim());
    return `<details class="card hz" data-hzi="${hi}" ${openHz.has(`${s.key}:${hi}`) ? "open" : ""}>
      <summary class="row" style="list-style:none;cursor:pointer;min-height:48px"><div class="grow"><div class="title">${esc(h.name)}</div>
        <div class="row wrap small" style="margin-top:4px">${bandChip(r.before, "Before ")}${bandChip(r.after, "After ")}<span class="muted">${h.controls.length} control${h.controls.length === 1 ? "" : "s"}</span>${ok ? "" : '<span class="chip amber">Needs info</span>'}</div></div><span class="muted">▾</span></summary>
      <div style="display:flex;flex-direction:column;gap:10px;margin-top:10px">
      <div class="row"><div class="grow"></div>${required.has(h.hazard_id) ? '<span class="chip blue">Required by the rules</span>' : `<button class="btn small ghost" data-rmh="${hi}">Remove hazard</button>`}</div>
      ${h.custom || !h.hazard_id ? '<div class="muted small">Added by you. An admin checks it before it joins the library.</div>' : ""}
      <div class="row"><b class="grow">Before controls</b>${bandChip(r.before)}</div>
      ${sliderHtml(`lb${hi}`, "Likelihood", h.likelihood_before, m.likelihood, "l")}
      ${sliderHtml(`cb${hi}`, "Consequence", h.consequence_before, m.consequence, "c")}
      <b>Controls, strongest first</b>
      ${levelRows}
      <div class="row"><select data-ownlevel="${hi}" style="max-width:150px">${LEVELS.map((l) => `<option value="${l}" ${l === "administrative" ? "selected" : ""}>${LEVEL_LABEL[l]}</option>`).join("")}</select>
        <input type="text" placeholder="+ Add your own control" data-own="${hi}" class="grow"><button class="btn small" data-addown="${hi}">Add</button></div>
      ${strongOffer}
      <div class="row"><b class="grow">After controls</b>${bandChip(r.after)}</div>
      ${trackHtml(h.likelihood_before * h.consequence_before, h.likelihood_after * h.consequence_after, m)}
      <div class="muted small">The ticked controls justify ${bandChip(band(r.jl, r.jc, m))}. Move the sliders if the real risk is different.</div>
      ${sliderHtml(`la${hi}`, "Likelihood after", h.likelihood_after, m.likelihood, "l")}
      ${sliderHtml(`ca${hi}`, "Consequence after", h.consequence_after, m.consequence, "c")}
      ${r.reasons.length ? `<div><label class="f" for="why${hi}">Reason needed</label><div class="muted small">${esc(r.reasons.join(" "))}</div>
        <textarea id="why${hi}" data-why="${hi}" style="min-height:64px" placeholder="For example: no isolator on site">${esc(h.after_reason || "")}</textarea></div>` : ""}
      <label class="f" for="resp${hi}">Person responsible</label><input id="resp${hi}" type="text" data-resp="${hi}" value="${esc(h.responsible)}">
      <label class="f" for="mon${hi}">How the controls are implemented, monitored and reviewed</label>
      <textarea id="mon${hi}" data-mon="${hi}" style="min-height:72px">${esc(h.monitor)}</textarea></div></details>`;
  }).join("");
  const otherHazards = lib.hazards.filter((h) => !h.unchecked && !s.hazards.some((x) => x.hazard_id === h.id));
  mount(layout({ title: `Step ${i + 1} of ${v.steps.length}`, body: `
    <div class="stepnav">${v.steps.map((x, j) => `<a href="#/swms/v/${v.id}/step/${j}" class="${j === i ? "cur" : x.reviewed ? "ok" : ""}" aria-label="Step ${j + 1}">${j + 1}</a>`).join("")}<div class="grow"></div>${saveState()}</div>
    ${s.changed && v.revision ? '<div class="chip blue">Changed in this revision</div>' : ""}
    <label class="f" for="act">Activity</label><input id="act" type="text" value="${esc(s.activity)}" placeholder="For example: isolate and prove dead">
    <label class="check ${s.high_risk ? "on" : ""}"><input type="checkbox" id="hr" ${s.high_risk ? "checked" : ""}><span><span class="t">High-risk construction work</span><span class="s">For example a fall over 2 m or work near energised electrical installations</span></span></label>
    ${hz ? '<div class="muted small">Tap a hazard to rate it and choose its controls.</div>' + hz : '<div class="muted">No hazards in this step yet.</div>'}
    <div class="card"><div class="title">Add a hazard</div>
      <select id="pickh" style="margin-top:6px"><option value="">Pick from the library…</option>${otherHazards.map((h) => `<option value="${h.id}">${esc(h.name)}</option>`).join("")}</select>
      <div class="row" style="margin-top:6px"><input id="ownh" type="text" placeholder="Or type your own" class="grow"><button class="btn small" id="addh">Add</button></div></div>
    <label class="check ${s.reviewed ? "on" : ""}" style="border-color:var(--green)"><input type="checkbox" id="rev" ${s.reviewed ? "checked" : ""}><span><span class="t">I have read this step: Reviewed</span><span class="s">Submit for approval stays locked until every step is ticked</span></span></label>
    <div class="row wrap"><button class="btn small ghost" id="up" ${i === 0 ? "disabled" : ""}>Move up</button><button class="btn small ghost" id="down" ${i === v.steps.length - 1 ? "disabled" : ""}>Move down</button>
      <div class="grow"></div><button class="btn small ghost" id="delstep" style="color:var(--red)">Delete step</button></div>`,
    footer: `<button class="btn secondary" id="prev">${i === 0 ? "Overview" : "Previous"}</button><button class="btn primary" id="next">${i === v.steps.length - 1 ? "Back to overview" : "Next step"}</button>`, nav: false }), (el) => {
    const rerender = () => { const y = window.scrollY; renderStep(i); window.scrollTo(0, y); };
    const hzAt = (e) => s.hazards[Number(e.dataset.h)];
    el.querySelectorAll("details.hz").forEach((d) => d.addEventListener("toggle", () => {
      const k = `${s.key}:${d.dataset.hzi}`; if (d.open) openHz.add(k); else openHz.delete(k);
    }));
    el.querySelector("#act").addEventListener("input", (e) => { s.activity = e.target.value; scheduleSave(); });
    el.querySelector("#hr").onchange = (e) => { s.high_risk = e.target.checked; scheduleSave(); rerender(); };
    el.querySelector("#rev").onchange = (e) => { s.reviewed = e.target.checked; scheduleSave(200); rerender(); };
    // sliders: live labels; re-render on release
    s.hazards.forEach((h, hi) => {
      const map = { [`lb${hi}`]: ["likelihood_before", "l"], [`cb${hi}`]: ["consequence_before", "c"], [`la${hi}`]: ["likelihood_after", "l"], [`ca${hi}`]: ["consequence_after", "c"] };
      for (const [id, [field, kind]] of Object.entries(map)) {
        const inp = el.querySelector(`#${id}`);
        if (!inp) continue;
        const lv = kind === "l" ? m.likelihood : m.consequence;
        inp.addEventListener("input", () => {
          const n = Number(inp.value);
          el.querySelector(`[data-out="${id}"]`).textContent = (kind === "l" ? lv[n - 1].letter + " " : n + " ") + lv[n - 1].label;
          el.querySelectorAll(`[data-desc="${id}"] div`).forEach((d) => d.classList.toggle("on", Number(d.dataset.lv) === n));
        });
        inp.addEventListener("change", () => {
          h[field] = Number(inp.value);
          if (field.endsWith("_before") && !h._afterTouched) { const r = rate(h); h.likelihood_after = r.jl; h.consequence_after = r.jc; }
          if (field.endsWith("_after")) h._afterTouched = true;
          scheduleSave(); rerender();
        });
      }
    });
    const resetAfter = (h) => { if (!h._afterTouched) { const r = rate(h); h.likelihood_after = r.jl; h.consequence_after = r.jc; } };
    el.querySelectorAll("[data-lib]").forEach((cb) => cb.onchange = () => {
      const h = hzAt(cb), c = libControl(Number(cb.dataset.lib));
      if (cb.checked) h.controls.push({ key: uuid(), control_id: c.id, text: c.text, level: c.level, custom: false, implement: "", photo_required: c.photo_required, photo_timing: "before_start", effect: c.effect });
      else h.controls = h.controls.filter((x) => x.control_id !== c.id);
      resetAfter(h); scheduleSave(); rerender();
    });
    el.querySelectorAll("[data-ck]").forEach((cb) => cb.onchange = () => {
      const h = hzAt(cb); h.controls = h.controls.filter((x) => x.key !== cb.dataset.ck); resetAfter(h); scheduleSave(); rerender();
    });
    const ctlByKey = (h, key) => h.controls.find((x) => x.key === key);
    el.querySelectorAll("[data-impl]").forEach((t) => t.addEventListener("input", () => { ctlByKey(hzAt(t), t.dataset.impl).implement = t.value; scheduleSave(); }));
    el.querySelectorAll("[data-photo]").forEach((t) => t.onchange = () => { ctlByKey(hzAt(t), t.dataset.photo).photo_required = t.checked; scheduleSave(); rerender(); });
    el.querySelectorAll("[data-timing]").forEach((t) => t.onchange = () => { ctlByKey(hzAt(t), t.dataset.timing).photo_timing = t.value; scheduleSave(); });
    el.querySelectorAll("[data-addown]").forEach((b) => b.onclick = () => {
      const hi = Number(b.dataset.addown), h = s.hazards[hi];
      const text = el.querySelector(`[data-own="${hi}"]`).value.trim();
      if (!text) return;
      h.controls.push({ key: uuid(), control_id: null, text, level: el.querySelector(`[data-ownlevel="${hi}"]`).value, custom: true, implement: "", photo_required: false, photo_timing: "before_start" });
      scheduleSave(); rerender();
    });
    el.querySelectorAll("[data-strong]").forEach((b) => b.onclick = () => {
      const h = hzAt(b), c = libControl(Number(b.dataset.strong));
      h.controls.push({ key: uuid(), control_id: c.id, text: c.text, level: c.level, custom: false, implement: "", photo_required: c.photo_required, photo_timing: "before_start", effect: c.effect });
      resetAfter(h); scheduleSave(); rerender();
    });
    el.querySelectorAll("[data-dismiss]").forEach((b) => b.onclick = () => { dismissed.add(`${s.key}:${b.dataset.dismiss}`); rerender(); });
    el.querySelectorAll("[data-why]").forEach((t) => t.addEventListener("input", () => { s.hazards[Number(t.dataset.why)].after_reason = t.value; scheduleSave(); }));
    el.querySelectorAll("[data-resp]").forEach((t) => t.addEventListener("input", () => { s.hazards[Number(t.dataset.resp)].responsible = t.value; scheduleSave(); }));
    el.querySelectorAll("[data-mon]").forEach((t) => t.addEventListener("input", () => { s.hazards[Number(t.dataset.mon)].monitor = t.value; scheduleSave(); }));
    el.querySelectorAll("[data-rmh]").forEach((b) => b.onclick = () => { s.hazards.splice(Number(b.dataset.rmh), 1); scheduleSave(); rerender(); });
    const addHazard = (h) => {
      const base = { likelihood_before: 3, consequence_before: 3, responsible: "Leading hand", monitor: cfg.default_monitor, after_reason: null, controls: [] };
      s.hazards.push({ ...base, ...h });
      openHz.add(`${s.key}:${s.hazards.length - 1}`);
      const nh = s.hazards[s.hazards.length - 1];
      const r = rate(nh); nh.likelihood_after = r.jl; nh.consequence_after = r.jc;
      scheduleSave(); rerender();
    };
    el.querySelector("#pickh").onchange = (e) => {
      const L = libHazard(Number(e.target.value)); if (!L) return;
      addHazard({ hazard_id: L.id, name: L.name, custom: false,
        controls: L.controls.filter((c) => c.required && !c.unchecked).map((c) => ({ key: uuid(), control_id: c.id, text: c.text, level: c.level, custom: false, implement: "", photo_required: c.photo_required, photo_timing: "before_start", effect: c.effect })) });
    };
    el.querySelector("#addh").onclick = () => { const n = el.querySelector("#ownh").value.trim(); if (n) addHazard({ hazard_id: null, name: n, custom: true }); };
    const move = async (d) => { const [x] = D.steps.splice(i, 1); D.steps.splice(i + d, 0, x); await saveNow(); go(`#/swms/v/${D.id}/step/${i + d}`); };
    el.querySelector("#up").onclick = () => move(-1);
    el.querySelector("#down").onclick = () => move(1);
    let armed = false;
    el.querySelector("#delstep").onclick = async () => {
      if (!armed) { armed = true; return toast("Tap Delete step again to delete it."); }
      D.steps.splice(i, 1); await saveNow(); go(`#/swms/v/${D.id}`);
    };
    el.querySelector("#prev").onclick = async () => { await saveNow(); go(i === 0 ? `#/swms/v/${D.id}` : `#/swms/v/${D.id}/step/${i - 1}`); };
    el.querySelector("#next").onclick = async () => { await saveNow(); D = await api(`/api/swms/versions/${D.id}`); go(i === v.steps.length - 1 ? `#/swms/v/${D.id}` : `#/swms/v/${D.id}/step/${i + 1}`); };
  });
}

// ---------------------------------------------------------------- read view (submitted, approved, superseded)
export function stepsReadHtml(v, { onHold = [] } = {}) {
  return v.steps.map((s, i) => `<section class="card ${s.changed && v.revision ? "changed" : ""} ${onHold.includes(i + 1) ? "onhold" : ""}">
    <div class="row"><div class="title grow">${i + 1}. ${esc(s.activity)}</div>${s.high_risk ? '<span class="chip red">High-risk work</span>' : ""}</div>
    ${onHold.includes(i + 1) ? '<div class="chip amber">On hold: waiting for approval of a change</div>' : ""}
    ${s.changed && v.revision ? '<div class="chip blue">Changed in this version</div>' : ""}
    ${s.hazards.map((h) => `<div style="margin-top:10px"><div class="row"><b class="grow">${esc(h.name)}</b>${bandChip(h.rating.before, "Before ")} ${bandChip(h.rating.after, "After ")}</div>
      <ul style="margin:6px 0">${h.controls.map((c) => `<li>${esc(c.text)} <span class="muted small">(${LEVEL_LABEL[c.level] || c.level})</span>${c.implement ? `<div class="muted small">${esc(c.implement)}</div>` : ""}${c.photo_required ? ' <span class="chip blue">Photo</span>' : ""}${c.sog ? `<div class="small"><a href="#/sog/${c.sog.id}">Follow SOG: ${esc(c.sog.title)}</a></div>` : ""}</li>`).join("")}</ul>
      ${h.after_reason ? `<div class="small" style="color:var(--amber)"><b>Reason for rating:</b> ${esc(h.after_reason)}</div>` : ""}
      <div class="muted small">Responsible: ${esc(h.responsible)}. ${esc(h.monitor)}</div></div>`).join("")}</section>`).join("");
}

function readView(v) {
  const jobQ = query().get("job");
  const sup = isSuper();
  mount(layout({ title: `${v.number} v${v.version}`, body: `
    <h2>${esc(v.title)}</h2>
    <div class="row wrap">${statusChip(v.status)}${v.task_type ? `<span class="chip">${esc(v.task_type)}</span>` : ""}${v.review_flag ? `<span class="chip amber">Review: ${esc(v.review_flag)}</span>` : ""}</div>
    ${v.status === "submitted" && v.can.approve_blocked ? `<div class="notice">${esc(v.can.approve_blocked)}</div>` : ""}
    ${revisionBanner(v)}
    <div class="card kv"><b>Site</b><span>${esc(v.site)}</span><b>Principal contractor</b><span>${esc(v.principal_contractor || "-")}</span>
      <b>Job task</b><span>${esc(v.job_task)}</span><b>Prepared by</b><span>${esc(v.author)}</span>
      <b>Approved by</b><span>${v.approved_by ? `${esc(v.approved_by)}, ${fmtDate(v.approved_at)}` : "-"}</span>
      <b>Review due</b><span>${v.review_due ? fmtDate(v.review_due, false) : "-"}</span>${v.minor ? "<b>Change</b><span>Minor (sign-ons carried over)</span>" : ""}</div>
    ${v.high_risk_categories.length ? `<div class="card"><div class="title">High-risk construction work</div><ul>${v.high_risk_categories.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></div>` : ""}
    <details class="card"><summary class="title">Licences, PPE, plant and site factors</summary>
      <div class="kv" style="margin-top:8px">${Object.keys(CL_NAMES).map((k) => `<b>${CL_NAMES[k]}</b><span>${esc((v.checklists[k] || []).join(", ") || "None")}</span>`).join("")}
      ${cfg.site_factors.map((f) => `<b>${esc(f.label)}</b><span>${esc(v.site_factors[f.key] || "-")}</span>`).join("")}</div></details>
    <h3>Job steps</h3>${stepsReadHtml(v)}
    ${v.roof ? `<h3>Working at heights</h3>${roofReadHtml(v.roof, cfg.roof)}` : ""}
    ${v.can.approve ? `<div class="card"><div class="title">Approve or send back</div>
      <p class="muted small">Approving locks this version and publishes it to the linked jobs. Workers on those jobs must sign it.</p>
      <label class="f" for="dn">Note (needed if sending back, or for a minor change)</label><textarea id="dn" style="min-height:64px"></textarea>
      ${v.roof_needs_review ? `<label class="check"><input type="checkbox" id="roofrev"><span class="t">I've reviewed the roof plan, anchors and rescue plan</span><span class="s">This roof job relies on harnesses instead of edge protection, scaffold or a platform.</span></label>` : ""}
      ${v.version > 1 ? `<label class="check"><input type="checkbox" id="minor"><span class="t">Minor change (typo or wording only). Earlier sign-ons carry over and nobody signs again.</span></label>` : ""}
      <div class="row" style="margin-top:8px"><button class="btn secondary grow" id="rej">Send back</button><button class="btn grow" id="appr">Approve</button></div></div>` : ""}
    <a class="btn secondary block" href="/api/swms/versions/${v.id}/pdf${jobQ ? "?job_id=" + jobQ : ""}" target="_blank" rel="noopener">PDF${jobQ ? " with this job's sign-ons" : ""}</a>
    ${v.can.revise ? `<a class="btn block" href="#/swms-revise/${v.swms_id}${jobQ ? "?job=" + jobQ : ""}">Job has changed: revise</a>` : ""}
    ${v.status === "approved" && v.is_current && sup ? `<details class="card"><summary class="title">Copy given to the principal contractor</summary>
      <label class="f" for="rc">Who received it</label><input id="rc" type="text" value="${esc(v.principal_contractor || "")}">
      <label class="f" for="me">How</label><select id="me"><option>Emailed</option><option>Printed copy</option><option>Shown on phone</option><option>Uploaded to their system</option></select>
      <button class="btn block" id="pcsave" style="margin-top:8px">Record it</button><div id="dels" class="muted small" style="margin-top:6px"></div></details>` : ""}
    ${v.jobs.length ? `<h3>Jobs using this SWMS</h3><div class="list">${v.jobs.map((j) => `<a class="card link" href="#/job/${j.id}/swms/${v.swms_id}"><b>${esc(j.title)}</b><div class="muted small">${esc(j.address)}</div></a>`).join("")}</div>` : ""}
    ${v.versions.length > 1 ? `<h3>Versions</h3><div class="row wrap">${v.versions.map((x) => `<a class="btn small ${x.id === v.id ? "" : "secondary"}" href="#/swms/v/${x.id}">v${x.version} ${STATUS[x.status] ? STATUS[x.status][1] : x.status}</a>`).join("")}</div>` : ""}` }), async (el) => {
    const appr = el.querySelector("#appr");
    if (appr) appr.onclick = async () => {
      try { await api(`/api/swms/versions/${v.id}/approve`, { method: "POST", body: { note: el.querySelector("#dn").value, minor: !!(el.querySelector("#minor") && el.querySelector("#minor").checked), roof_reviewed: !!(el.querySelector("#roofrev") && el.querySelector("#roofrev").checked) } }); toast("Approved and published"); D = null; go(`#/swms/v/${v.id}`); }
      catch (e) { toast(e.message, 6000); }
    };
    const rej = el.querySelector("#rej");
    if (rej) rej.onclick = async () => {
      try { await api(`/api/swms/versions/${v.id}/reject`, { method: "POST", body: { note: el.querySelector("#dn").value } }); toast("Sent back to the author"); D = null; go("#/swms?status=submitted"); }
      catch (e) { toast(e.message, 6000); }
    };
    const pc = el.querySelector("#pcsave");
    if (pc) {
      const show = async () => {
        const d = await api(`/api/swms/versions/${v.id}/deliveries`);
        el.querySelector("#dels").innerHTML = d.map((x) => `${esc(x.recipient)}: ${esc(x.method)}, ${fmtDate(x.at)} by ${esc(x.by)}`).join("<br>") || "Not recorded yet.";
      };
      show();
      pc.onclick = async () => {
        try { await api(`/api/swms/versions/${v.id}/deliveries`, { method: "POST", body: { recipient: el.querySelector("#rc").value, method: el.querySelector("#me").value, job_id: jobQ ? Number(jobQ) : null } }); toast("Recorded"); show(); }
        catch (e) { toast(e.message); }
      };
    }
  });
}

// ---------------------------------------------------------------- Job has changed
route("/swms-revise/(\\d+)", async (sid) => {
  await loadCfg();
  const jobQ = query().get("job");
  const photos = [];
  const draw = () => mount(layout({ title: "Job has changed", body: `
    <p class="muted">A published SWMS is never edited. This makes a new version for approval. Workers see the changed steps as on hold until it is approved, then everyone signs again.</p>
    <div class="f">What changed?</div>
    <div class="list">${cfg.revision_reasons.filter((r) => r.key !== "review_due" || true).map((r) => `<label class="check"><input type="radio" name="rr" value="${r.key}"><span class="t">${esc(r.label)}</span></label>`).join("")}</div>
    <label class="f" for="note">Describe the change (dictation works)</label><textarea id="note"></textarea>
    <button class="btn secondary block" id="ph">Add a photo</button><div class="thumbs" id="thumbs">${photos.map(() => '<span class="chip green">Photo added</span>').join("")}</div>
    <div class="notice">If no approver can be reached, stop work. There is no interim approval.</div>
    <button class="btn big" id="go">Start the revision</button>` }), (el) => {
    el.querySelector("#ph").onclick = async () => { try { const id = await takeAndUpload({ evidence: false }); if (id) { photos.push(id); toast("Photo added"); el.querySelector("#thumbs").innerHTML += '<span class="chip green">Photo added</span>'; } } catch (e) { toast(e.message); } };
    el.querySelectorAll("input[name=rr]").forEach((r) => r.onchange = () => el.querySelectorAll(".check").forEach((c) => c.classList.toggle("on", c.querySelector("input").checked)));
    el.querySelector("#go").onclick = async () => {
      const r = el.querySelector("input[name=rr]:checked");
      if (!r) return toast("Pick what changed.");
      try {
        const v = await api(`/api/swms/${sid}/revise`, { method: "POST", body: { reason: r.value, note: el.querySelector("#note").value, photo_ids: photos, job_id: jobQ ? Number(jobQ) : null } });
        D = null; go(`#/swms/v/${v.id}${jobQ ? "?job=" + jobQ : ""}`);
      } catch (e) { toast(e.message, 5000); }
    };
  });
  draw();
}, { online: true });
