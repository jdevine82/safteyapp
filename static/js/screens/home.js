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
      <button class="btn" type="submit" ${state.online ? "" : "disabled"}>Show me what I need</button>
    </form>
    <a class="btn big" href="#/take5/new">Start Take 5</a>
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

route("/assistant", async () => {
  const text = sessionStorage.getItem("ask") || "";
  if (!text) return go("#/");
  const r = await api("/api/assistant", { method: "POST", body: { text } });
  if (r.emergency) return emergency();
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
    <div class="notice">These are suggestions only. You and your supervisor remain responsible for the Take 5.</div>` }), (el) => {
    el.querySelectorAll("[data-take5]").forEach((b) => b.addEventListener("click", () => {
      sessionStorage.setItem("take5-prefill", b.dataset.take5);
      go("#/take5/new");
    }));
  });
}, { online: true });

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
    ${lib.task_types.map((t) => `<details class="card"><summary class="title">${esc(t.name)} ${t.high_risk ? '<span class="chip red">SWMS required</span>' : ""}</summary>
      ${t.hazards.map((l) => { const h = hz[l.hazard_id]; if (!h) return ""; return `<div style="margin-top:10px"><b>${esc(h.name)}</b> ${l.required ? '<span class="chip red">Required</span>' : ""}
        <ul>${h.controls.map((c) => `<li>${esc(c.text)} <span class="ctl-level">${level[c.level] || c.level}</span>${c.photo_required ? ' <span class="chip blue">Photo</span>' : ""}</li>`).join("")}</ul></div>`; }).join("")}
    </details>`).join("")}
    <div class="notice">The starter library is a draft from the spec. A supervisor should review it before real use.</div>` }));
});
