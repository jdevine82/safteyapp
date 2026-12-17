import { api } from "../api.js";
import { idb } from "../idb.js";
import { go, isSuper, layout, mount, route, state } from "../core.js";
import { esc, fmtTime, icons, jobChip, statusChip, toast } from "../ui.js";
import { flush, pending } from "../sync.js";

function jobCard(j) {
  const st = jobChip(j);
  const warn = j.needs && j.needs.swms_required ? '<div class="small" style="color:var(--red);font-weight:600">SWMS required for this task</div>' : "";
  return `<a class="card link" href="#/job/${j.id}"><div class="row"><div class="grow">
    <div class="title">${esc(j.title)}</div>
    <div class="muted">${esc(j.address)}${j.scheduled_start ? ", " + fmtTime(j.scheduled_start) : ""}</div>${warn}</div>${st}</div></a>`;
}

route("/", async () => {
  let data;
  if (state.online) {
    try { data = await api("/api/home"); } catch (e) { if (e.status !== 0) throw e; }
  }
  if (!data) {
    const jobs = (await idb.get("kv", "jobs")) || [];
    const today = new Date().toDateString();
    data = { jobs: jobs.filter((j) => j.scheduled_start && new Date(j.scheduled_start).toDateString() === today), attention: [], unread: 0 };
  }
  const b = state.branding || {};
  const initials = state.me.name.split(/\s+/).map((p) => p[0]).slice(0, 2).join("").toUpperCase();
  const first = state.me.name.split(/\s+/)[0];
  const hero = `<header class="hero"><div class="row">
      ${b.logo ? `<img class="logo" src="${esc(b.logo)}" alt="${esc(b.business_name)}">` : `<div class="brand">${esc(b.business_name || "Border to Border")}</div>`}
      <div class="grow"></div><a class="acct" href="#/me" aria-label="My account">${esc(initials)}</a></div>
      <div class="tagline">${esc(b.tagline || "We make it happen")}</div>
      <div class="hi">Hi ${esc(first)}</div></header>`;
  const q = await pending();
  const body = `
    <form id="ask" class="card" style="display:flex;flex-direction:column;gap:8px">
      <label for="asktext" class="title">What are you about to do?</label>
      <textarea id="asktext" rows="2" placeholder="For example: replacing a ceiling fan at Smith St, on a ladder" style="min-height:72px"></textarea>
      <div class="muted small">Tap the microphone on your keyboard to speak.</div>
      <button class="btn" type="submit">${state.online ? "Show me what I need" : "Pick the task (offline)"}</button>
    </form>
    <a class="btn big" href="#/take5/new">Start Take 5</a>
    ${state.online ? `<a class="btn secondary block" href="#/take5/photo">${icons.camera} Start Take 5 from a photo</a>` : ""}
    <a class="btn secondary block" href="#/incident/new/near_miss" ${state.online ? "" : 'aria-disabled="true"'}>Report a near miss</a>
    ${q.length ? `<a class="card link amber" href="#/queue"><div class="title">${q.length} waiting to upload</div><div class="muted">Saved on this phone. Uploads when you have signal.</div></a>` : ""}
    <h3>Today's jobs</h3>
    <div class="list">${data.jobs.length ? data.jobs.map(jobCard).join("") : '<div class="muted">No jobs scheduled for you today.</div>'}</div>
    ${data.attention.length ? `<h3>Needs attention</h3><div class="list">${data.attention.map((a) =>
      `<a class="card link ${a.kind}" href="${esc(a.url)}">${esc(a.text)}</a>`).join("")}</div>` : ""}
    ${data.unread ? `<a class="btn ghost" href="#/me/notifications">${data.unread} new notification${data.unread > 1 ? "s" : ""}</a>` : ""}`;
  mount(layout({ hero, body }), (el) => {
    el.querySelector("#ask").addEventListener("submit", (e) => {
      e.preventDefault();
      const t = el.querySelector("#asktext").value.trim();
      if (!t) return;
      sessionStorage.setItem("ask", t);
      go("#/assistant");
    });
  });
});

const EMERGENCY = ["shock", "electrocuted", "injury", "injured", "fire", "collapse", "unconscious", "bleeding", "fell", "fallen", "burn", "not breathing"]; // same as the server list

// Offline, or when the server can't be reached: a task picker using keyword matching on the cached library.
async function offlinePicker(text) {
  const lib = await idb.get("kv", "library");
  const said = " " + text.toLowerCase().replace(/[^a-z0-9]+/g, " ") + " ";
  const scored = (lib ? lib.task_types : []).map((t) => {
    let n = 0;
    for (const k of t.keywords || []) if (said.includes(" " + k.toLowerCase() + " ")) n += 2 + k.split(" ").length;
    for (const w of t.name.toLowerCase().split(/\s+/)) if (w.length > 3 && said.includes(" " + w + " ")) n += 1;
    return [t, n];
  }).sort((a, b) => b[1] - a[1]);
  const top = scored.filter(([, n]) => n > 0).slice(0, 3).map(([t]) => t);
  const rest = scored.map(([t]) => t).filter((t) => !top.includes(t));
  const btn = (t) => `<button class="btn ${top.includes(t) ? "" : "secondary"} block" data-tt="${t.id}" style="margin-top:6px">${esc(t.name)}${t.high_risk ? " (SWMS required)" : ""}</button>`;
  mount(layout({ title: "Pick the task", body: `
    <div class="card amber"><div class="title">No signal</div><p>Pick the task to start your Take 5. Suggestions come from the library saved on this phone.</p></div>
    <div class="card"><div class="muted small">You said</div><p>${esc(text)}</p></div>
    ${top.length ? `<h3>Best matches</h3>${top.map(btn).join("")}` : ""}
    <details class="card"><summary class="title">All tasks</summary>${rest.map(btn).join("")}</details>` }), (el) => {
    el.querySelectorAll("[data-tt]").forEach((b) => b.onclick = () => {
      sessionStorage.setItem("take5-prefill", JSON.stringify({ task_type_id: Number(b.dataset.tt), task_text: text, ask_text: text }));
      go("#/take5/new");
    });
  });
}

route("/assistant", async () => {
  const text = sessionStorage.getItem("ask") || "";
  if (!text) return go("#/");
  const low = " " + text.toLowerCase() + " ";
  if (EMERGENCY.some((w) => low.includes(" " + w + " "))) return emergency(); // emergencies skip everything else
  if (!state.online) return offlinePicker(text);
  let r;
  try { r = await api("/api/assistant", { method: "POST", body: { text } }); }
  catch (e) { if (e.status === 0) return offlinePicker(text); throw e; }
  if (r.emergency) return emergency();
  let aiHazards = [];
  const cardHtml = (c) => {
    const cls = { required: "red", warning: "amber", form: "", point: "", pick: "" }[c.type] || "";
    const btn = c.action && c.action.take5 ? `<button class="btn block" data-take5='${esc(JSON.stringify(c.action.take5))}' style="margin-top:8px">${c.type === "pick" ? "Pick and start Take 5" : "Start Take 5"}</button>` : c.url ? `<a class="btn block" href="${esc(c.url)}" style="margin-top:8px">Open</a>` : "";
    const label = c.type === "required" ? '<span class="chip red">Required</span>' : c.type === "warning" ? '<span class="chip amber">Warning</span>' : "";
    return `<div class="card ${cls}"><div class="row"><div class="title grow">${esc(c.title)}</div>${label}</div>
      <p>${esc(c.text)}</p>${c.rule ? `<div class="muted small">Why: ${esc(c.rule)}</div>` : ""}${btn}</div>`;
  };
  mount(layout({ title: "Suggestions", body: `
    <div class="card"><div class="muted small">You said</div><p>${esc(text)}</p></div>
    ${r.task_type ? `<div class="row wrap"><span class="chip blue">${esc(r.task_type.name)}</span>${r.job ? `<span class="chip">${esc(r.job.title)}, ${esc(r.job.address)}</span>` : ""}</div>` : ""}
    ${r.cards.map(cardHtml).join("")}
    ${r.other_tasks.length ? `<div class="muted small">Not right? Also matched: ${r.other_tasks.map((t) => esc(t.name)).join(", ")}</div>` : ""}
    <div id="ai">${r.ai && r.ai.available ? '<div class="card"><div class="title">Checking with AI for anything else…</div><div class="muted small">The cards above are ready to use now.</div></div>'
      : `<div class="muted small">${esc((r.ai && r.ai.reason) || "")}</div>`}</div>
    <div class="notice">These are suggestions only. You and your supervisor remain responsible for the Take 5.</div>` }), (el) => {
    const wireTake5 = (root) => root.querySelectorAll("[data-take5]").forEach((b) => b.addEventListener("click", () => {
      const pre = JSON.parse(b.dataset.take5);
      if (aiHazards.length) pre.ai_hazards = aiHazards;
      sessionStorage.setItem("take5-prefill", JSON.stringify(pre));
      go("#/take5/new");
    }));
    wireTake5(el);
    if (!(r.ai && r.ai.available)) return;
    const box = el.querySelector("#ai");
    const askAi = async (answers = []) => {
      let a;
      try {
        a = await api("/api/ai/assistant", { method: "POST", body: { text, task_type_id: r.task_type ? r.task_type.id : null,
          job_id: r.job ? r.job.id : null, answers } });
      } catch (e) { box.innerHTML = `<div class="muted small">AI suggestions didn't load: ${esc(e.message)}</div>`; return; }
      if (a.emergency) return emergency();
      if (!a.ok) { box.innerHTML = `<div class="muted small">${esc(a.reason)}</div>`; return; }
      aiHazards = a.hazards.map((h) => ({ hazard_id: h.hazard_id, name: h.name, in_library: h.in_library, why: h.why }));
      const tag = '<span class="chip ai">AI suggestion</span>';
      const parts = [];
      if (a.task_type) {
        const pre = { task_type_id: a.task_type.id, job_id: r.job ? r.job.id : null, task_text: text, ask_text: text };
        parts.push(`<div class="card"><div class="row"><div class="title grow">${r.task_type ? "Could this be" : "This looks like"}: ${esc(a.task_type.name)}</div>${tag}</div>
          ${a.task_type.high_risk ? '<p class="small" style="color:var(--red);font-weight:600">High-risk task: a SWMS is required.</p>' : ""}
          <button class="btn ${r.task_type ? "secondary" : ""} block" data-take5='${esc(JSON.stringify(pre))}' style="margin-top:8px">Start Take 5 for this task</button></div>`);
      }
      if (a.questions.length) {
        parts.push(`<div class="card blue"><div class="row"><div class="title grow">A quick question</div>${tag}</div>
          ${a.questions.map((q, i) => `<p style="margin-bottom:4px">${esc(q)}</p><div class="chips" data-q="${i}">
            ${["Yes", "No", "Not sure"].map((o) => `<button type="button" data-a="${o}" aria-pressed="false">${o}</button>`).join("")}</div>`).join("")}
          <button class="btn small" id="answer" style="margin-top:8px">Update suggestions</button></div>`);
      }
      if (a.hazards.length) parts.push(`<div class="card"><div class="row"><div class="title grow">Hazards to look for</div>${tag}</div>
        <ul>${a.hazards.map((h) => `<li><b>${esc(h.name)}</b>${h.why ? `: ${esc(h.why)}` : ""}${h.in_library ? "" : ' <span class="muted small">(not yet verified)</span>'}</li>`).join("")}</ul>
        <div class="muted small">These are offered, not ticked, when you start the Take 5.</div></div>`);
      if (a.points.length) parts.push(`<div class="card"><div class="row"><div class="title grow">Points to record</div>${tag}</div>
        <ul>${a.points.map((p) => `<li>${esc(p)}</li>`).join("")}</ul></div>`);
      if (a.forms.length) parts.push(...a.forms.map((f) => `<div class="card"><div class="row"><div class="title grow">${esc(f.name)}</div>${tag}</div>
        <p>${esc(f.why)}</p><a class="btn secondary block" href="#/fill/${f.id}">Open form</a></div>`));
      box.innerHTML = parts.join("") + `<div class="notice">${esc(a.disclaimer)}</div>`;
      wireTake5(box);
      box.querySelectorAll("[data-q] button").forEach((b) => b.onclick = () => {
        b.parentElement.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b ? "true" : "false"));
      });
      const ans = box.querySelector("#answer");
      if (ans) ans.onclick = () => {
        const answers = a.questions.map((q, i) => {
          const sel = box.querySelector(`[data-q="${i}"] [aria-pressed=true]`);
          return sel ? { question: q, answer: sel.dataset.a } : null;
        }).filter(Boolean);
        if (!answers.length) return toast("Tap an answer first.");
        box.innerHTML = '<div class="card"><div class="title">Updating…</div></div>';
        askAi(answers);
      };
    };
    askAi();
  });
});

export function emergency() {
  mount(layout({ title: "Emergency", body: `
    <div class="card red"><div class="title">Is someone hurt or in danger?</div>
    <p>Call 000 first. Make the area safe if you can, look after the person, and tell your supervisor.</p></div>
    <a class="btn call000" href="tel:000">${icons.phone} Call 000</a>
    <a class="btn block secondary" href="#/incident/new/injury">Report the incident</a>
    <div class="notice">For a death, serious injury or illness, or a dangerous incident, your supervisor must call SafeWork NSW on 13 10 50 straight away.</div>` }));
}
route("/emergency", async () => emergency());

route("/queue", async () => {
  const q = await pending();
  mount(layout({ title: "Waiting to upload", body: `
    <p class="muted">These are saved on this phone and upload when you open the app with signal.</p>
    <div class="list">${q.map((e) => `<div class="card"><div class="title">${e.kind === "take5" ? "Take 5" : "Control photo"}</div>
      <div class="muted">${esc(e.label || "")}. Saved ${esc(new Date(e.queued_at).toLocaleString("en-AU"))}</div>
      ${e.error ? `<div class="err">Last try: ${esc(e.error)}</div>` : ""}</div>`).join("") || '<div class="muted">Nothing waiting.</div>'}</div>
    <button class="btn block" id="go" ${state.online ? "" : "disabled"}>Upload now</button>` }), (el) => {
    el.querySelector("#go").onclick = async () => {
      const r = await flush();
      toast(r.sent ? `${r.sent} uploaded` : r.failed ? "Some items could not upload. See the message." : "Nothing to upload.");
      go("#/queue");
    };
  });
});

route("/library", async () => {
  const lib = state.online ? await api("/api/library") : await idb.get("kv", "library");
  if (!lib) throw new Error("The library isn't on this phone yet. Open the app once with signal.");
  const hz = Object.fromEntries(lib.hazards.map((h) => [h.id, h]));
  const level = { eliminate: "Remove the hazard", substitute: "Substitute", isolate: "Isolate", engineer: "Engineering", administrative: "Procedure", ppe: "PPE" };
  const canPin = state.online && isSuper(state.me);
  const pinbar = (tt, type, id, mode) => `<div class="pinbar">
    <button type="button" data-pin="${tt}/${type}/${id}" data-mode="${mode === "pin" ? "clear" : "pin"}" aria-pressed="${mode === "pin"}">${mode === "pin" ? "Pinned" : "Pin to top"}</button>
    <button type="button" data-pin="${tt}/${type}/${id}" data-mode="${mode === "block" ? "clear" : "block"}" aria-pressed="${mode === "block"}">${mode === "block" ? "Blocked" : "Block"}</button></div>`;
  mount(layout({ title: "Library", backTo: false, body: `
    ${state.online ? `<div class="list">
      <a class="card link" href="#/swms?status=approved"><div class="title">SWMS</div><div class="muted small">Approved safe work method statements</div></a>
      <a class="card link" href="#/sogs"><div class="title">SOGs</div><div class="muted small">Standard operating guidelines to read and follow</div></a>
      <a class="card link" href="#/competency"><div class="title">Competency sign-offs</div><div class="muted small">Training questions and practical checks</div></a>
      <a class="card link" href="#/equipment"><div class="title">Equipment register</div><div class="muted small">Test and tag, ladders, harnesses, EWPs</div></a>
      <a class="card link" href="#/chemicals"><div class="title">Chemicals and refrigerants</div><div class="muted small">Safety data sheets, handling and stock</div></a>
    </div>` : ""}
    <h3>Hazard library</h3>
    <p class="muted">Hazards and controls for each task type, strongest controls first.</p>
    ${canPin ? '<p class="muted small">Supervisors: pin a hazard or control to the top of the suggestions for a task, or block one that should never be offered. Items required by a rule can\'t be blocked.</p>' : ""}
    ${lib.task_types.map((t) => `<details class="card"><summary class="title">${esc(t.name)} ${t.high_risk ? '<span class="chip red">SWMS required</span>' : ""}</summary>
      ${t.jobs_count ? `<div class="muted small" style="margin-top:6px">Ranked by use on the last ${t.jobs_count} Take 5s for this task.</div>` : ""}
      ${t.hazards.map((l) => { const h = hz[l.hazard_id]; if (!h) return ""; return `<div style="margin-top:10px"><b>${esc(h.name)}</b> ${l.required ? '<span class="chip red">Required</span>' : ""}${l.pinned ? ' <span class="chip">Pinned</span>' : ""}${l.learned ? ' <span class="chip">Often added</span>' : ""}
        ${canPin && !l.required ? pinbar(t.id, "hazard", h.id, l.pinned ? "pin" : null) : ""}
        <ul>${h.controls.map((c) => { const m = (t.control_pins || {})[c.id]; return `<li${m === "block" ? ' style="opacity:.55"' : ""}>${esc(c.text)} <span class="ctl-level">${level[c.level] || c.level}</span>${c.photo_required ? ' <span class="chip blue">Photo</span>' : ""}${m === "pin" ? ' <span class="chip">Pinned</span>' : m === "block" ? ' <span class="chip">Blocked</span>' : ""}
          ${canPin && !c.required ? pinbar(t.id, "control", c.id, m) : ""}</li>`; }).join("")}</ul></div>`; }).join("")}
      ${canPin && (t.hazard_blocks || []).length ? `<div style="margin-top:10px"><div class="muted small">Blocked for this task</div>${t.hazard_blocks.map((id) => hz[id] ? `<div><b style="opacity:.6">${esc(hz[id].name)}</b>${pinbar(t.id, "hazard", id, "block")}</div>` : "").join("")}</div>` : ""}
    </details>`).join("")}
    <div class="notice">The starter library is a draft from the spec. A supervisor should review it before real use.</div>` }), (el) => {
    el.querySelectorAll("[data-pin]").forEach((b) => b.onclick = async () => {
      const [task_type_id, item_type, item_id] = b.dataset.pin.split("/");
      const open = [...el.querySelectorAll("details")].map((x) => x.open);
      try {
        await api("/api/suggestion-pins", { method: "POST", body: { task_type_id: Number(task_type_id), item_type, item_id: Number(item_id), mode: b.dataset.mode } });
        toast(b.dataset.mode === "clear" ? "Cleared" : b.dataset.mode === "pin" ? "Pinned to the top for this task" : "Blocked for this task");
        await go("#/library");
        document.querySelectorAll("details").forEach((x, i) => { if (open[i]) x.open = true; });
      } catch (e) { toast(e.message); }
    });
  });
});
