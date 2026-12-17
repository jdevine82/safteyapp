// Take 5: six steps, works offline. Autosaves at every step to the phone.
import { api, ApiError } from "../api.js";
import { idb } from "../idb.js";
import { go, layout, mount, route, state } from "../core.js";
import { compressImage, esc, getPosition, icons, pickPhoto, signaturePad, toast, uuid } from "../ui.js";
import { flush, photoURL, queue, savePhoto } from "../sync.js";

const STEPS = 6;
const LEVEL_ORDER = ["eliminate", "substitute", "isolate", "engineer", "administrative", "ppe"];
const LEVEL_LABEL = { eliminate: "Remove the hazard", substitute: "Substitute", isolate: "Isolate", engineer: "Engineering / equipment", administrative: "Procedure / behaviour", ppe: "PPE" };
let d = null; // the draft
let lib = null, jobs = [], staff = [];

const save = () => idb.set("kv", "take5-draft", d);

async function loadData() {
  lib = (state.online ? await api("/api/library").catch(() => null) : null) || (await idb.get("kv", "library"));
  jobs = (await idb.get("kv", "jobs")) || [];
  staff = (await idb.get("kv", "staff")) || [];
  if (state.online) {
    try { jobs = await api("/api/jobs/snapshot"); idb.set("kv", "jobs", jobs); } catch (_) { /* cached */ }
  }
}

function newDraft() {
  const pre = JSON.parse(sessionStorage.getItem("take5-prefill") || "{}");
  sessionStorage.removeItem("take5-prefill");
  return { id: uuid(), started_at: new Date().toISOString(), step: 1, job_id: pre.job_id || null, location_text: "",
           task_type_id: pre.task_type_id || null, task_text: pre.task_text || "", area_photos: [], hazards: [],
           what_is_different: "", swms_or_permit_applies: null, decision: null, signers: [], gps: null, suggestions: {},
           ask_text: pre.ask_text || null, ai_items: (pre.ai_hazards || []).map((h) => ({ ...h, key: uuid(), from: "assistant" })),
           ai_note: null, sp: undefined };
}

const hazardById = (id) => lib.hazards.find((h) => h.id === id);
const taskType = () => lib.task_types.find((t) => t.id === d.task_type_id);

route("/take5/new", async () => {
  await loadData();
  if (!lib) throw new Error("The hazard library isn't on this phone yet. Open the app once with signal, then try again.");
  const existing = await idb.get("kv", "take5-draft");
  const pre = sessionStorage.getItem("take5-prefill");
  if (existing && !pre) {
    return mount(layout({ title: "Take 5", body: `<div class="card amber"><div class="title">You have a Take 5 in progress</div>
      <p>Started ${esc(new Date(existing.started_at).toLocaleString("en-AU"))}, on step ${existing.step} of ${STEPS}.</p></div>
      <button class="btn big" id="cont">Carry on</button><button class="btn secondary block" id="fresh">Start a new one</button>` }), (el) => {
      el.querySelector("#cont").onclick = () => { d = existing; show(); };
      el.querySelector("#fresh").onclick = async () => { d = newDraft(); await save(); show(); };
    });
  }
  d = newDraft();
  await save();
  getPosition().then((p) => { if (p && d) { d.gps = p; save(); } });
  show();
});

function show() {
  d.ai_items = d.ai_items || []; // drafts saved before phase 3
  const fn = [null, step1, step2, step3, step4, step5, step6][d.step];
  fn();
}

function frame(title, body, { nextLabel = "Next", nextDisabled = false, extraFooter = "" } = {}) {
  return layout({ title: "Take 5", step: d.step, steps: STEPS, nav: false, body: `<h2>${title}</h2>${body}`,
    footer: `<button class="btn secondary" id="back">Back</button>${extraFooter}<button class="btn primary" id="next" ${nextDisabled ? "disabled" : ""}>${nextLabel}</button>` });
}

function wire(el, onNext) {
  el.querySelector("#back").onclick = async () => {
    if (d.step === 1) { go("#/"); return; }
    d.step--; await save(); show();
  };
  el.querySelector("#next").onclick = async () => {
    const err = await onNext();
    if (err) { toast(err); return; }
    d.step++; await save(); show();
  };
}

// ---- Step 1: job and task
function step1() {
  const isToday = (j) => j.scheduled_start && new Date(j.scheduled_start).toDateString() === new Date().toDateString();
  const today = jobs.filter(isToday);
  const queueJobs = jobs.filter((j) => !isToday(j) && j.in_my_queue);
  const later = jobs.filter((j) => !isToday(j) && !j.in_my_queue && !j.joined_here);
  const picked = jobs.filter((j) => j.joined_here && !isToday(j) && !j.in_my_queue);
  const jobOpt = (j) => `<label class="check ${d.job_id === j.id ? "on" : ""}"><input type="radio" name="job" value="${j.id}" ${d.job_id === j.id ? "checked" : ""}>
    <span><span class="t">${esc(j.title)}</span><span class="s">${esc(j.address)}${j.job_number ? " · #" + esc(j.job_number) : ""}${j.client ? " · " + esc(j.client) : ""}</span></span></label>`;
  const types = lib.task_types.map((t) => `<label class="check ${d.task_type_id === t.id ? "on" : ""}"><input type="radio" name="tt" value="${t.id}" ${d.task_type_id === t.id ? "checked" : ""}>
    <span><span class="t">${esc(t.name)}</span>${t.high_risk ? '<span class="s" style="color:var(--red)">High-risk: a SWMS is required</span>' : ""}</span></label>`).join("");
  const openQueue = queueJobs.some((j) => j.id === d.job_id) || (!today.length && queueJobs.length <= 8);
  mount(frame("Which job, and what task?", `
    <p class="muted">Time and GPS are recorded automatically.</p>
    ${d.photo_first && d.ai_pretick ? `<div class="card blue"><div class="title">From your photo</div><p class="small">${d.task_type_id ? "The AI picked the task below. Change it if it's wrong." : "The AI couldn't tell the task. Pick it below."} Then pick the job.</p></div>` : ""}
    <h3>Job</h3><div class="list" id="joblist">${picked.map(jobOpt).join("")}${today.map(jobOpt).join("") || '<div class="muted">Nothing booked for you today on this phone.</div>'}
    ${queueJobs.length ? `<details ${openQueue ? "open" : ""}><summary>Your queue (${queueJobs.length})</summary><div class="list" style="margin-top:8px">${queueJobs.map(jobOpt).join("")}</div></details>` : ""}
    ${later.length ? `<details><summary class="muted">Other jobs on this phone (${later.length})</summary><div class="list" style="margin-top:8px">${later.map(jobOpt).join("")}</div></details>` : ""}
    ${state.online ? `<details id="findjob"><summary>Find another job</summary>
      <input type="search" id="jobq" placeholder="Job number, address, client or description" autocomplete="off" style="margin-top:8px">
      <div class="list" id="jobres" style="margin-top:8px"></div></details>` : ""}
    <label class="check ${d.job_id === null && d.location_text ? "on" : ""}"><input type="radio" name="job" value="" ${d.job_id === null && d.location_text ? "checked" : ""}><span><span class="t">Not in ServiceM8: type the location</span></span></label>
    <input type="text" id="loc" placeholder="Site address or location" value="${esc(d.location_text)}" class="${d.job_id === null ? "" : "hidden"}"></div>
    <h3>Task</h3><div class="list">${types}</div>
    <label class="f" for="tt-text">Anything to add about the task? (optional)</label>
    <input type="text" id="tt-text" value="${esc(d.task_text)}" placeholder="For example: bedroom 2, high ceiling">`), (el) => {
    const loc = el.querySelector("#loc");
    const bindJob = (r) => r.addEventListener("change", () => {
      d.job_id = r.value ? Number(r.value) : null;
      loc.classList.toggle("hidden", d.job_id !== null);
      if (d.job_id === null) loc.focus();
      el.querySelectorAll("input[name=job]").forEach((x) => x.closest(".check").classList.toggle("on", x.checked));
      const j = jobs.find((x) => x.id === d.job_id) || found.find((x) => x.id === d.job_id);
      if (j && j.task_type && !d.task_type_id) {
        d.task_type_id = j.task_type.id;
        const tt = el.querySelector(`input[name=tt][value="${j.task_type.id}"]`);
        if (tt) { tt.checked = true; tt.closest(".check").classList.add("on"); }
      }
    });
    el.querySelectorAll("input[name=job]").forEach(bindJob);
    // search every open job; picking one adds you to its crew in the app when you press Next
    let found = [], timer, seq = 0;
    const q = el.querySelector("#jobq"), res = el.querySelector("#jobres");
    if (q) q.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const text = q.value.trim(), my = ++seq;
        if (text.length < 2) { res.innerHTML = ""; return; }
        try {
          const r = await api(`/api/jobs/search?q=${encodeURIComponent(text)}`);
          if (my !== seq) return;
          found = r;
          res.innerHTML = found.length ? found.map(jobOpt).join("") : '<div class="muted">No open jobs match.</div>';
          res.querySelectorAll("input[name=job]").forEach(bindJob);
        } catch (e) { if (my === seq) res.innerHTML = `<div class="err">${esc(e.message)}</div>`; }
      }, 300);
    });
    el.querySelectorAll("input[name=tt]").forEach((r) => r.addEventListener("change", () => {
      d.task_type_id = Number(r.value);
      el.querySelectorAll("input[name=tt]").forEach((x) => x.closest(".check").classList.toggle("on", x.checked));
    }));
    wire(el, async () => {
      d.location_text = loc.value.trim();
      d.task_text = el.querySelector("#tt-text").value.trim();
      if (d.job_id === null && !d.location_text) return "Pick a job or type the location.";
      if (!d.task_type_id) return "Pick the task.";
      if (d.job_id && !jobs.some((j) => j.id === d.job_id)) {
        // picked from search: join the job so it's on this phone and the Take 5 is filed against it
        let full;
        try { full = await api(`/api/jobs/${d.job_id}/join`, { method: "POST" }); } catch (e) { return e.message; }
        full.joined_here = true;
        jobs.push(full);
        idb.set("kv", "jobs", jobs);
      }
      d.sp = undefined; // look up the starting point again for this job and task
      if (d.ai_pretick && !d.ai_applied) {
        const t0 = taskType();
        if (t0) for (const l of t0.hazards.filter((x) => x.required)) addHazard(hazardById(l.hazard_id), l.reason, "rule");
        for (const it of d.ai_items) addAiItem(it, it.name, true);
        d.ai_applied = true;
      }
      // prefill hazards required by rules for this task (only those; nothing else is pre-ticked)
      const t = taskType();
      if (!d.hazards.length && t) {
        for (const l of t.hazards.filter((x) => x.required)) addHazard(hazardById(l.hazard_id), l.reason, "rule");
      }
      return null;
    });
  });
}

// Remember what was suggested and what the worker did with it (feeds ranking and the review queue).
function note(itemType, id, source, outcome, text) {
  const k = `${itemType}-${source}-${id || "t-" + (text || "").toLowerCase()}`;
  d.suggestions[k] = { item_type: itemType, item_id: id || null, source, outcome, text: id ? null : text };
}

function controlOrder(t) {
  const score = (t && t.control_score) || {}, pins = (t && t.control_pins) || {};
  return (a, b) => (LEVEL_ORDER.indexOf(a.level) - LEVEL_ORDER.indexOf(b.level))
    || ((pins[b.id] === "pin") - (pins[a.id] === "pin")) || ((score[b.id] || 0) - (score[a.id] || 0));
}

function addHazard(h, reason, source = "library", { aiControlIds = [], checkedIds = [] } = {}) {
  if (!h || d.hazards.some((x) => x.hazard_id === h.id)) return;
  const t = taskType();
  const pins = (t && t.control_pins) || {};
  const controls = [...h.controls].filter((c) => c.required || pins[c.id] !== "block").sort(controlOrder(t)).map((c) => ({
    key: uuid(), control_id: c.id, text: c.text, level: c.level, custom: false, photo_required: c.photo_required,
    required: c.required, photo_later: false, photo_ids: [], checked: c.required || checkedIds.includes(c.id), unchecked: c.unchecked,
    pinned: pins[c.id] === "pin", ai: aiControlIds.includes(c.id),
    source: aiControlIds.includes(c.id) ? "ai" : checkedIds.includes(c.id) ? source : "library" }));
  d.hazards.push({ key: uuid(), hazard_id: h.id, name: h.name, custom: false, required_reason: reason || null,
                   residual_risk: null, controls, source });
}

// An AI suggestion the worker ticked. Nothing is pre-ticked; AI controls are offered, not chosen.
// pretick: Jason's choice (2026-12-17) for the photo-first Take 5. The AI's hazards and controls start
// ticked and the worker unticks what's wrong. Elsewhere AI items are offered, not ticked.
function addAiItem(it, name, pretick = false) {
  const h = it.hazard_id && hazardById(it.hazard_id);
  if (h) {
    const existed = d.hazards.some((x) => x.hazard_id === h.id);
    addHazard(h, null, "ai", { aiControlIds: it.control_ids || [] });
    const hz = d.hazards.find((x) => x.hazard_id === h.id);
    if (hz && pretick) for (const c of hz.controls) if ((it.control_ids || []).includes(c.control_id)) { c.checked = true; c.ai = true; c.source = "ai"; }
    if (hz && it.control_text && !(it.control_ids || []).length && !hz.controls.some((c) => c.text.toLowerCase() === it.control_text.toLowerCase()))
      hz.controls.push({ key: uuid(), control_id: null, text: it.control_text, level: "administrative", custom: true, ai: true, source: "ai",
                         photo_required: false, photo_later: false, photo_ids: [], checked: pretick });
    if (hz && !existed && pretick) hz.preticked = true;
    return;
  }
  d.hazards.push({ key: uuid(), hazard_id: null, name, custom: true, residual_risk: null, source: "ai", ai_key: it.key, preticked: pretick,
    controls: it.control_text ? [{ key: uuid(), control_id: null, text: it.control_text, level: "administrative", custom: true, ai: true,
      source: "ai", photo_required: false, photo_later: false, photo_ids: [], checked: pretick }] : [] });
}

// ---- Start from a photo: take the photo first, AI picks the task and ticks hazards and controls
route("/take5/photo", async () => {
  await loadData();
  if (!lib) throw new Error("The hazard library isn't on this phone yet. Open the app once with signal, then try again.");
  d = newDraft();
  d.photo_first = true;
  await save();
  getPosition().then((p) => { if (p && d) { d.gps = p; save(); } });
  const page = (msg) => mount(layout({ title: "Take 5 from a photo", body: `
    <div class="card"><div class="title">Take a photo of the work area</div>
      <p class="muted">The AI picks the task and ticks the hazards and controls it sees. You check every one, untick what's wrong and add what it missed.</p></div>
    <button class="btn big" id="snap">${icons.camera} Take photo</button>
    ${msg ? `<div class="card"><div class="title">${esc(msg)}</div></div>` : ""}
    <a class="btn secondary block" href="#/take5/new">Start without a photo instead</a>` }), (el) => {
    el.querySelector("#snap").onclick = async () => {
      const f = await pickPhoto();
      if (!f) return;
      const blob = await compressImage(f);
      const pos = d.gps || {};
      d.area_photos.push(await savePhoto(blob, { kind: "photo", lat: pos.lat, lng: pos.lng }));
      await save();
      page("Looking at the photo… this takes about 10 to 20 seconds.");
      el.querySelectorAll("button, a").forEach((b) => b.setAttribute("disabled", ""));
      try {
        const fd = new FormData();
        fd.append("files", blob, "photo.jpg");
        const r = await api("/api/ai/photo-hazards", { method: "POST", form: fd });
        if (!r.ok) toast(`${r.reason} Pick the task and hazards yourself.`, 6000);
        else {
          if (r.task_type) d.task_type_id = r.task_type.id;
          d.ai_items = r.items.map((i) => ({ ...i, key: uuid(), from: "photo" }));
          d.ai_pretick = true;
          d.ai_note = !r.photo_usable ? "The photo wasn't clear enough for good suggestions." : r.note || null;
          if (!r.items.length) toast("The AI didn't spot anything. Pick the hazards yourself.", 5000);
        }
      } catch (e) { toast(e.message, 5000); }
      d.step = 1; await save(); show();
    };
  });
  if (!state.online) return page("No signal. Start without a photo, or try again with signal.");
  page();
});

// ---- Step 2: photo
async function step2() {
  const thumbs = await Promise.all(d.area_photos.map(async (id) => `<img src="${await photoURL(id)}" alt="Work area photo">`));
  mount(frame("Take a photo of the work area", `
    <p class="muted">The photo is kept with this Take 5. Try to avoid people's faces and their belongings.</p>
    <button class="btn big secondary" id="snap">${icons.camera} Take photo</button>
    <div class="thumbs">${thumbs.join("")}</div>`, { nextLabel: d.area_photos.length ? "Next" : "Next without a photo" }), (el) => {
    el.querySelector("#snap").onclick = async () => {
      const f = await pickPhoto();
      if (!f) return;
      const blob = await compressImage(f);
      const pos = d.gps || {};
      d.area_photos.push(await savePhoto(blob, { kind: "photo", lat: pos.lat, lng: pos.lng }));
      await save();
      step2();
    };
    wire(el, async () => null);
  });
}

// ---- Step 3: hazards
async function loadStartingPoint() {
  if (d.sp !== undefined || !state.online || (!d.job_id && !d.task_type_id)) return;
  d.sp = null;
  try {
    const q = new URLSearchParams();
    if (d.job_id) q.set("job_id", d.job_id);
    if (d.task_type_id) q.set("task_type_id", d.task_type_id);
    d.sp = (await api(`/api/take5-starting-point?${q}`)).starting_point;
  } catch (_) { d.sp = null; }
  await save();
}

async function step3() {
  await loadStartingPoint();
  const t = taskType();
  const total = t ? t.jobs_count : 0;
  const suggested = t ? t.hazards : []; // already ranked: required, pinned, then by recent use
  const chosen = new Set(d.hazards.map((h) => h.hazard_id).filter(Boolean));
  const row = (h, sub, checked, attrs, chip = "") => `<label class="check ${checked ? "on" : ""}"><input type="checkbox" ${attrs} ${checked ? "checked" : ""}>
    <span><span class="t">${esc(h.name)} ${chip}</span><span class="s">${esc(sub)}</span></span></label>`;
  const aiByHazard = Object.fromEntries(d.ai_items.filter((i) => i.hazard_id).map((i) => [i.hazard_id, i]));
  const sugHtml = suggested.map((l) => {
    const h = hazardById(l.hazard_id);
    if (!h) return "";
    const seen = aiByHazard[h.id];
    let sub = l.required ? (l.reason || "Required") : total && l.used ? `Used on ${l.used} of the last ${total} similar jobs`
      : (h.hint || "Suggested for this task");
    if (seen) sub += ` · AI: ${seen.seen || seen.why || "also suggested"}`;
    const chip = (l.pinned ? '<span class="chip">Pinned</span>' : l.learned ? '<span class="chip">Often added</span>' : "")
      + (seen ? ' <span class="chip ai">AI suggestion</span>' : "");
    return row(h, sub, chosen.has(h.id), `data-h="${h.id}"`, chip);
  }).join("");
  const suggestedIds = new Set(suggested.map((l) => l.hazard_id));
  const aiIds = new Set(d.ai_items.map((i) => i.hazard_id).filter(Boolean));
  const extra = d.hazards.filter((h) => !h.ai_key && (h.custom || (h.hazard_id && !suggestedIds.has(h.hazard_id) && !aiIds.has(h.hazard_id))));
  const extraHtml = extra.map((h) => row(h, h.custom ? "Added by you · sent to admin to check" : h.source === "past_job" ? "From the earlier Take 5" : "Added from the library", true, `data-key="${h.key}"`)).join("");
  const others = lib.hazards.filter((h) => !suggestedIds.has(h.id) && !chosen.has(h.id) && !h.unchecked);
  const sp = d.sp && !d.sp_used ? `<div class="card"><div class="title">Start from an earlier Take 5?</div>
      <p class="muted small">T5-${d.sp.number}, ${esc(d.sp.why)}, ${esc(new Date(d.sp.date).toLocaleDateString("en-AU"))}. Copies its ${d.sp.hazards.length} hazard${d.sp.hazards.length > 1 ? "s" : ""} and controls. You still check each one.</p>
      <button class="btn small" id="usesp">Use it as a starting point</button></div>` : "";
  const conf = { high: "Likely", medium: "Possible", low: "Unsure" };
  const aiRow = (it) => {
    const on = it.hazard_id ? chosen.has(it.hazard_id) : d.hazards.some((h) => h.ai_key === it.key);
    const sub = [it.seen || it.why, it.confidence ? conf[it.confidence] : null, it.in_library ? null : "Not yet verified"].filter(Boolean).join(" · ");
    return `<label class="check ${on ? "on" : ""}"><input type="checkbox" data-ai="${it.key}" ${on ? "checked" : ""}>
      <span class="grow"><span class="t">${esc(it.name)} <span class="chip ai">AI suggestion</span></span><span class="s">${esc(sub)}</span>
      ${!it.in_library && !on ? `<input type="text" data-aiedit="${it.key}" value="${esc(it.edit ?? it.name)}" aria-label="Change the wording before adding" style="margin-top:6px">` : ""}</span></label>`;
  };
  const canAi = state.online && d.area_photos.length;
  const aiHtml = `<section class="card" style="display:flex;flex-direction:column;gap:8px">
      <div class="row"><div class="title grow">AI suggestions</div>${canAi ? `<button class="btn small secondary" id="aiphoto">${icons.camera} ${d.ai_items.some((i) => i.from === "photo") ? "Ask again" : "Suggest from photo"}</button>` : ""}</div>
      ${!d.area_photos.length ? '<div class="muted small">Go back a step and take a work-area photo to get suggestions from it.</div>' : !state.online ? '<div class="muted small">Needs signal. The library suggestions above work offline.</div>' : ""}
      ${d.ai_note ? `<div class="muted small">${esc(d.ai_note)}</div>` : ""}
      <div class="list" id="ailist">${d.ai_items.filter((i) => !(i.hazard_id && suggestedIds.has(i.hazard_id))).map(aiRow).join("")}</div>
      ${d.ai_items.length ? '<div class="notice">AI suggestions can miss hazards or get them wrong. Check the site yourself.</div>' : ""}</section>`;
  mount(frame("What hazards are here?", `
    <p class="muted">${t ? `Suggested for ${esc(t.name.toLowerCase())}.` : ""} Tick each one that is here today.</p>
    ${d.ai_applied ? '<div class="card amber"><div class="title">The AI ticked some of these from your photo</div><p class="small">Check each one. Untick anything that isn\'t here and tick anything it missed. The AI can miss hazards.</p></div>' : ""}
    ${sp}
    <div class="list">${sugHtml}${extraHtml}</div>
    ${aiHtml}
    <details class="card"><summary class="title">Add another hazard</summary>
      <div class="list" style="margin-top:10px">
        <select id="pick"><option value="">Pick from the library…</option>${others.map((h) => `<option value="${h.id}">${esc(h.name)}</option>`).join("")}</select>
        <div class="row"><input type="text" id="own" placeholder="Or type your own hazard" class="grow"><button class="btn small" id="addown">Add</button></div>
      </div></details>`), (el) => {
    el.querySelectorAll("input[data-h]").forEach((cb) => cb.addEventListener("change", async () => {
      const h = hazardById(Number(cb.dataset.h));
      const l = suggested.find((x) => x.hazard_id === h.id) || {};
      if (cb.checked && aiByHazard[h.id] && !l.required) addAiItem(aiByHazard[h.id], h.name);
      else if (cb.checked) addHazard(h, l.required ? l.reason : null, l.required ? "rule" : "library");
      else d.hazards = d.hazards.filter((x) => x.hazard_id !== h.id);
      cb.closest(".check").classList.toggle("on", cb.checked);
      await save();
    }));
    el.querySelectorAll("input[data-key]").forEach((cb) => cb.addEventListener("change", async () => {
      if (!cb.checked) { d.hazards = d.hazards.filter((x) => x.key !== cb.dataset.key); await save(); step3(); }
    }));
    el.querySelectorAll("input[data-aiedit]").forEach((inp) => inp.addEventListener("input", () => {
      d.ai_items.find((i) => i.key === inp.dataset.aiedit).edit = inp.value; save();
    }));
    el.querySelectorAll("input[data-ai]").forEach((cb) => cb.addEventListener("change", async () => {
      const it = d.ai_items.find((i) => i.key === cb.dataset.ai);
      if (cb.checked) {
        const name = (it.edit ?? it.name).trim() || it.name;
        it.edited = !it.in_library && name !== it.name;
        addAiItem(it, name);
      } else d.hazards = d.hazards.filter((h) => (it.hazard_id ? h.hazard_id !== it.hazard_id : h.ai_key !== it.key));
      await save(); step3();
    }));
    const aiBtn = el.querySelector("#aiphoto");
    if (aiBtn) aiBtn.onclick = async () => {
      aiBtn.disabled = true; aiBtn.textContent = "Looking at the photo…";
      try {
        const f = new FormData();
        for (const id of d.area_photos.slice(0, 3)) {
          const rec = await idb.get("blobs", id);
          if (rec) f.append("files", rec.blob, "photo.jpg");
        }
        if (d.task_type_id) f.append("task_type_id", d.task_type_id);
        if (d.task_text) f.append("task_text", d.task_text);
        const r = await api("/api/ai/photo-hazards", { method: "POST", form: f });
        if (!r.ok) { d.ai_note = r.reason; }
        else {
          const keep = d.ai_items.filter((i) => i.from !== "photo");
          const known = new Set(keep.map((i) => i.hazard_id || i.name.toLowerCase()));
          const fresh = r.items.filter((i) => !known.has(i.hazard_id || i.name.toLowerCase())).map((i) => ({ ...i, key: uuid(), from: "photo" }));
          d.ai_items = [...keep, ...fresh];
          d.ai_note = !r.photo_usable ? "The photo wasn't clear enough. Try another one." : r.note || (fresh.length ? null : "Nothing extra spotted in the photo.");
        }
      } catch (e) { d.ai_note = e.message; }
      await save(); step3();
    };
    const usesp = el.querySelector("#usesp");
    if (usesp) usesp.onclick = async () => {
      for (const x of d.sp.hazards) {
        const h = hazardById(x.hazard_id);
        if (h) addHazard(h, null, "past_job", { checkedIds: x.control_ids });
      }
      d.sp_used = true; await save(); step3();
    };
    el.querySelector("#pick").addEventListener("change", async (e) => {
      if (!e.target.value) return;
      addHazard(hazardById(Number(e.target.value)), null, "user");
      await save(); step3();
    });
    el.querySelector("#addown").onclick = async () => {
      const name = el.querySelector("#own").value.trim();
      if (!name) return;
      d.hazards.push({ key: uuid(), hazard_id: null, name, custom: true, residual_risk: null, controls: [], source: "user" });
      await save(); step3();
    };
    wire(el, async () => {
      if (!d.hazards.length) return "Tick at least one hazard.";
      // record what was offered and what was chosen
      const ids = new Set(d.hazards.map((h) => h.hazard_id).filter(Boolean));
      for (const l of suggested) note("hazard", l.hazard_id, l.required ? "rule" : "library", ids.has(l.hazard_id) ? "accepted" : "rejected");
      for (const it of d.ai_items) {
        const hz = it.hazard_id ? d.hazards.find((h) => h.hazard_id === it.hazard_id) : d.hazards.find((h) => h.ai_key === it.key);
        note("hazard", it.hazard_id, "ai", !hz ? "rejected" : it.edited ? "edited" : "accepted", it.hazard_id ? null : it.name);
      }
      if (d.sp_used) for (const x of d.sp.hazards) note("hazard", x.hazard_id, "past_job", ids.has(x.hazard_id) ? "accepted" : "rejected");
      return null;
    });
  });
}

// ---- Step 4: controls
async function step4() {
  const t = taskType();
  const use = (t && t.control_use) || {};
  const total = t ? t.jobs_count : 0;
  const parts = [];
  for (const h of d.hazards) {
    const ctl = await Promise.all(h.controls.map(async (c) => {
      const sub = [LEVEL_LABEL[c.level] || c.level];
      if (c.required) sub.push("Required");
      if (c.custom && c.ai) sub.push("Not yet verified · sent to admin to check if you use it");
      else if (c.custom) sub.push("Added by you · sent to admin to check");
      else if (c.unchecked) sub.push("Not yet checked by admin");
      else if (total && use[c.control_id]) sub.push(`Used on ${use[c.control_id]} of the last ${total} similar jobs`);
      if (c.pinned) sub.push("Pinned by a supervisor");
      let photo = "";
      if (c.checked && c.photo_required) {
        const th = await Promise.all(c.photo_ids.map(async (id) => `<img src="${await photoURL(id)}" alt="Control photo">`));
        photo = `<div style="margin:6px 0 4px 38px"><div class="chip blue">Photo required</div>
          <div class="row wrap" style="margin-top:6px"><button class="btn small" data-photo="${c.key}">${icons.camera} Take photo</button>
          <label class="row small"><input type="checkbox" data-later="${c.key}" ${c.photo_later ? "checked" : ""} style="width:22px;height:22px"> Add later today</label></div>
          <div class="thumbs" style="margin-top:6px">${th.join("")}</div></div>`;
      }
      return `<label class="check ${c.checked ? "on" : ""}"><input type="checkbox" data-c="${c.key}" ${c.checked ? "checked" : ""}>
        <span><span class="t">${esc(c.text)}${c.ai ? ' <span class="chip ai">AI suggestion</span>' : ""}</span><span class="s">${esc(sub.join(" · "))}</span></span></label>${photo}`;
    }));
    const rk = (lvl) => `<button type="button" class="${lvl}" data-risk="${h.key}" data-lvl="${lvl}" aria-pressed="${h.residual_risk === lvl}">${lvl[0].toUpperCase() + lvl.slice(1)}</button>`;
    parts.push(`<section class="card" style="display:flex;flex-direction:column;gap:8px">
      <div class="title">${esc(h.name)}</div>
      ${(((h.hazard_id && hazardById(h.hazard_id)) || {}).sogs || []).map((g) => `<a class="small" href="#/sog/${g.id}" target="_blank">SOG: ${esc(g.title)}</a>`).join("")}
      ${ctl.join("") || '<div class="muted">No library controls for this hazard. Add your own below.</div>'}
      <div class="row"><input type="text" placeholder="Add your own control" data-own="${h.key}" class="grow">
        <button class="btn small" data-addown="${h.key}" aria-label="Add your own control">+ Add</button></div>
      <div class="muted small" style="font-weight:600">Risk left after these controls</div>
      <div class="seg">${rk("low")}${rk("medium")}${rk("high")}</div></section>`);
  }
  mount(frame("How will you control them?", `<p class="muted">Strongest controls are listed first. Tick each one you will use.</p>
    ${d.ai_applied ? '<div class="card amber"><div class="title">Controls marked AI suggestion were ticked by the AI</div><p class="small">Untick any you won\'t actually use.</p></div>' : ""}${parts.join("")}`), (el) => {
    const find = (key) => { for (const h of d.hazards) for (const c of h.controls) if (c.key === key) return c; };
    el.querySelectorAll("input[data-c]").forEach((cb) => cb.addEventListener("change", async () => {
      const c = find(cb.dataset.c); c.checked = cb.checked;
      await save(); if (c.photo_required) step4(); else cb.closest(".check").classList.toggle("on", cb.checked);
    }));
    el.querySelectorAll("[data-photo]").forEach((b) => b.addEventListener("click", async (e) => {
      e.preventDefault();
      const f = await pickPhoto({ evidence: true });
      if (!f) return;
      const c = find(b.dataset.photo);
      const pos = (await getPosition(5000)) || d.gps || {};
      c.photo_ids.push(await savePhoto(await compressImage(f), { kind: "evidence", lat: pos.lat, lng: pos.lng }));
      c.photo_later = false;
      await save(); step4();
    }));
    el.querySelectorAll("[data-later]").forEach((cb) => cb.addEventListener("change", async () => { find(cb.dataset.later).photo_later = cb.checked; await save(); }));
    el.querySelectorAll("[data-risk]").forEach((b) => b.addEventListener("click", async () => {
      d.hazards.find((h) => h.key === b.dataset.risk).residual_risk = b.dataset.lvl; await save(); step4();
    }));
    el.querySelectorAll("[data-addown]").forEach((b) => b.addEventListener("click", async () => {
      const inp = el.querySelector(`[data-own="${b.dataset.addown}"]`);
      const text = inp.value.trim(); if (!text) return;
      d.hazards.find((h) => h.key === b.dataset.addown).controls.push({ key: uuid(), control_id: null, text, level: "administrative",
        custom: true, source: "user", photo_required: false, photo_later: false, photo_ids: [], checked: true });
      await save(); step4();
    }));
    wire(el, async () => {
      for (const h of d.hazards) {
        if (!h.controls.some((c) => c.checked)) return `Tick or add a control for: ${h.name}`;
        if (!h.residual_risk) return `Rate the risk left for: ${h.name}`;
        for (const c of h.controls) if (c.checked && c.photo_required && !c.photo_ids.length && !c.photo_later)
          return `Take the photo for "${c.text}" or choose Add later today.`;
      }
      // Controls are alternatives, so an unticked library control isn't a rejection. Only AI controls and
      // ones copied from an earlier Take 5 count as rejected when left unticked.
      for (const h of d.hazards) for (const c of h.controls) {
        if (c.required || (c.custom && !c.ai)) continue;
        const src = c.ai ? "ai" : c.source === "past_job" ? "past_job" : "library";
        if (src === "library" && !c.checked) continue;
        note("control", c.control_id, src, c.checked ? "accepted" : "rejected", c.control_id ? null : c.text);
      }
      return null;
    });
  });
}

// ---- Step 5: decision
function step5() {
  const worst = ["low", "medium", "high"][Math.max(...d.hazards.map((h) => ["low", "medium", "high"].indexOf(h.residual_risk)))];
  const cls = { low: "green", medium: "amber", high: "red" }[worst];
  const sw = (v, label) => `<button type="button" data-sw="${v}" aria-pressed="${d.swms_or_permit_applies === v}">${label}</button>`;
  mount(frame("Is it safe to proceed?", `
    <div class="card"><div class="title">${d.hazards.length} hazard${d.hazards.length > 1 ? "s" : ""}, all with controls</div>
      <div class="muted">${esc(d.hazards.map((h) => h.name).join(", "))}</div>
      <div style="margin-top:6px"><span class="chip ${cls}">Residual risk: ${worst}</span></div></div>
    <label class="f" for="diff">What is different about this job today?</label>
    <textarea id="diff" placeholder="For example: tenant home, wet roof, new apprentice">${esc(d.what_is_different)}</textarea>
    <div class="f">Does a SWMS or permit apply to this task?</div>
    <div class="seg">${sw("no", "No")}${sw("yes", "Yes")}${sw("unsure", "Not sure")}</div>
    <div class="list" style="margin-top:8px">
      <label class="check ${d.decision === "proceed" ? "on" : ""}"><input type="radio" name="dec" value="proceed" ${d.decision === "proceed" ? "checked" : ""}><span class="t">Safe to proceed</span></label>
      <label class="check ${d.decision === "stop" ? "on" : ""}" style="border-color:var(--red)"><input type="radio" name="dec" value="stop" ${d.decision === "stop" ? "checked" : ""}><span class="t" style="color:var(--red)">Stop and call my supervisor</span></label>
    </div>
    <div class="notice">Any stop, or a high residual risk, needs your supervisor to acknowledge before work starts.</div>`, { nextLabel: "Next: sign on" }), (el) => {
    el.querySelector("#diff").addEventListener("input", (e) => { d.what_is_different = e.target.value; save(); });
    el.querySelectorAll("[data-sw]").forEach((b) => b.addEventListener("click", async () => { d.swms_or_permit_applies = b.dataset.sw; await save(); step5(); }));
    el.querySelectorAll("input[name=dec]").forEach((r) => r.addEventListener("change", async () => { d.decision = r.value; await save(); step5(); }));
    wire(el, async () => {
      if (!d.what_is_different.trim()) return "Say what is different about this job today.";
      if (!d.decision) return "Choose safe to proceed, or stop.";
      return null;
    });
  });
}

// ---- Step 6: sign on and submit
function step6() {
  const me = state.me;
  if (!d.signers.length) d.signers.push({ user_id: me.id, name: me.name, note: me.is_apprentice ? "apprentice" : null, png: null });
  const job = jobs.find((j) => j.id === d.job_id);
  const photoCount = d.hazards.reduce((n, h) => n + h.controls.reduce((m, c) => m + (c.checked ? c.photo_ids.length : 0), 0), 0);
  const avail = staff.filter((s) => !d.signers.some((x) => x.user_id === s.id));
  const anyApprentice = d.signers.some((s) => s.note === "apprentice") || me.is_apprentice;
  const signerHtml = d.signers.map((s, i) => `<div class="card">
    <div class="row"><div class="title grow">${esc(s.name)}${s.note ? `, ${esc(s.note)}` : ""}</div>
      ${s.png ? `<span class="chip green">Signed ${esc(new Date(s.signed_at).toLocaleTimeString("en-AU", { hour: "numeric", minute: "2-digit" }))}</span>` : ""}</div>
    ${s.png ? `<div class="sig-done row"><img src="${s.png}" alt="Signature of ${esc(s.name)}"><button class="btn small ghost" data-resign="${i}">Sign again</button>${i ? `<button class="btn small ghost" data-remove="${i}">Remove</button>` : ""}</div>`
      : `<canvas class="sigpad" data-pad="${i}" aria-label="Sign here with your finger"></canvas>
         <div class="row" style="margin-top:6px"><button class="btn small ghost" data-clear="${i}">Clear</button><div class="grow"></div>${i ? `<button class="btn small ghost" data-remove="${i}">Remove</button>` : ""}<button class="btn small" data-sign="${i}">Save signature</button></div>`}
    </div>`).join("");
  mount(layout({ title: "Take 5", step: 6, steps: STEPS, nav: false, body: `<h2>Sign on</h2>
      <p class="muted">${esc(job ? `${job.title}, ${job.address}` : d.location_text)}. Time and GPS are recorded when you sign.${photoCount ? ` ${photoCount} control photo${photoCount > 1 ? "s" : ""} added.` : ""}</p>
      ${signerHtml}
      ${avail.length ? `<div class="row"><select id="addp" class="grow"><option value="">Add a crew member…</option>${avail.map((s) => `<option value="${s.id}">${esc(s.name)}${s.is_apprentice ? " (apprentice)" : ""}</option>`).join("")}</select></div>` : ""}
      ${anyApprentice ? '<div class="notice">An apprentice\'s Take 5 also needs a supervisor co-sign. Your supervisor will be asked.</div>' : ""}
      ${!state.online ? '<div class="card amber"><div class="title">Offline</div><p>This will be saved on this phone and upload when you have signal. The PDF is made when it uploads.</p></div>'
        : '<button class="btn secondary block" id="pdf">Submit and download PDF</button>'}`,
    footer: `<button class="btn secondary" id="back">Back</button><button class="btn primary" id="submit">Submit Take 5</button>` }), (el) => {
    const pads = {};
    el.querySelectorAll("[data-pad]").forEach((c) => { pads[c.dataset.pad] = signaturePad(c); });
    el.querySelectorAll("[data-clear]").forEach((b) => b.onclick = () => pads[b.dataset.clear].clear());
    el.querySelectorAll("[data-sign]").forEach((b) => b.onclick = async () => {
      const p = pads[b.dataset.sign];
      if (p.isEmpty()) return toast("Sign in the box with your finger first.");
      const pos = await getPosition(4000);
      Object.assign(d.signers[b.dataset.sign], { png: p.toDataURL(), signed_at: new Date().toISOString(), lat: pos && pos.lat, lng: pos && pos.lng });
      if (pos) d.gps = pos;
      await save(); step6();
    });
    el.querySelectorAll("[data-resign]").forEach((b) => b.onclick = async () => { d.signers[b.dataset.resign].png = null; await save(); step6(); });
    el.querySelectorAll("[data-remove]").forEach((b) => b.onclick = async () => { d.signers.splice(Number(b.dataset.remove), 1); await save(); step6(); });
    const addp = el.querySelector("#addp");
    if (addp) addp.onchange = async () => {
      const s = staff.find((x) => x.id === Number(addp.value));
      if (s) d.signers.push({ user_id: s.id, name: s.name, note: s.is_apprentice ? "apprentice" : null, png: null });
      await save(); step6();
    };
    el.querySelector("#back").onclick = async () => { d.step = 5; await save(); show(); };
    el.querySelector("#submit").onclick = () => submit(el, false);
    const pdfBtn = el.querySelector("#pdf");
    if (pdfBtn) pdfBtn.onclick = () => submit(el, true);
  });
}

function buildPayload() {
  const signedTimes = d.signers.map((s) => s.signed_at).sort();
  const photos = [...d.area_photos];
  const hazards = d.hazards.map((h) => ({
    hazard_id: h.hazard_id, name: h.name, custom: h.custom, residual_risk: h.residual_risk, source: h.source || "library",
    controls: h.controls.filter((c) => c.checked).map((c) => {
      photos.push(...c.photo_ids);
      return { control_id: c.control_id, text: c.text, level: c.level, custom: c.custom, photo_required: c.photo_required,
               source: c.ai ? "ai" : c.custom ? "user" : (c.source || "library"),
               photo_later: c.photo_later && !c.photo_ids.length, photo_ids: c.photo_ids };
    }),
  }));
  const suggestions = Object.entries(d.suggestions).map(([k, v]) => {
    if (typeof v === "object") return v;
    const [item_type, id] = k.split("-"); // drafts saved before phase 3
    return { item_type, item_id: Number(id), source: "library", outcome: v };
  });
  return {
    photos,
    payload: { id: d.id, job_id: d.job_id, location_text: d.location_text || null, task_type_id: d.task_type_id,
      task_text: d.task_text || null, started_at: d.started_at, signed_at: signedTimes[signedTimes.length - 1],
      lat: d.gps && d.gps.lat, lng: d.gps && d.gps.lng, gps_accuracy_m: d.gps && d.gps.accuracy,
      what_is_different: d.what_is_different, swms_or_permit_applies: d.swms_or_permit_applies, decision: d.decision,
      completed_offline: !state.online, hazards, area_photo_ids: d.area_photos,
      signatures: d.signers.map((s) => ({ user_id: s.user_id, name: s.name, note: s.note, signed_at: s.signed_at, lat: s.lat, lng: s.lng, png: s.png })),
      suggestions, ask_text: d.ask_text || null },
  };
}

async function submit(el, withPdf) {
  if (d.signers.some((s) => !s.png)) return toast("Everyone listed must sign, or remove them.");
  el.querySelectorAll(".footer-actions .btn, #pdf").forEach((b) => (b.disabled = true));
  const { payload, photos } = buildPayload();
  const job = jobs.find((j) => j.id === d.job_id);
  await queue({ id: d.id, kind: "take5", payload, photos, label: job ? job.title : d.location_text });
  await idb.del("kv", "take5-draft");
  const id = d.id;
  d = null;
  if (state.online) {
    const r = await flush();
    const left = (await idb.get("outbox", id));
    if (!left) {
      toast("Take 5 submitted");
      if (withPdf) window.open(`/api/take5/${id}/pdf`, "_blank");
      return go(`#/take5/${id}`);
    }
    if (left.error) {
      toast(left.error, 6000);
      return go("#/queue");
    }
  }
  mount(layout({ title: "Saved on this phone", body: `<div class="card green"><div class="title">Take 5 saved</div>
    <p>It will upload the next time you open the app with signal. The PDF is made when it uploads.</p></div>
    <a class="btn big" href="#/">Done</a>` }));
}
