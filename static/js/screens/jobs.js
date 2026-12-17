import { api } from "../api.js";
import { idb } from "../idb.js";
import { go, isSuper, layout, mount, route, state } from "../core.js";
import { esc, fmtDate, fmtTime, getPosition, icons, jobChip, statusChip, toast } from "../ui.js";

const jobCard = (j) => `<a class="card link" href="#/job/${j.id}"><div class="row"><div class="grow">
      <div class="title">${esc(j.title)}</div><div class="muted">${esc(j.address)}${j.job_number ? " · #" + esc(j.job_number) : ""}${j.scheduled_start ? ", " + fmtDate(j.scheduled_start) : ""}</div></div>
      ${jobChip(j)}</div></a>`;

route("/jobs(?:/(mine|today|week|all))?", async (scope = "mine") => {
  let body;
  const tab = (s, l) => `<a class="btn small ${scope === s ? "" : "secondary"}" href="#/jobs/${s}">${l}</a>`;
  if (scope === "mine") {
    let booked, queue;
    if (state.online) ({ booked, queue } = await api("/api/jobs/mine"));
    else {
      const saved = (await idb.get("kv", "jobs")) || [];
      booked = saved.filter((j) => j.scheduled_start && !j.in_my_queue);
      queue = saved.filter((j) => j.in_my_queue);
    }
    body = `<h3>Booked for you</h3><div class="list">${booked.map(jobCard).join("") || '<div class="muted">Nothing booked for you from yesterday to two weeks out.</div>'}</div>
      <h3>Your queue in ServiceM8</h3><div class="list">${queue.map(jobCard).join("") || '<div class="muted">No jobs in your queue.</div>'}</div>`;
  } else {
    const jobs = state.online ? await api(`/api/jobs?scope=${scope}`) : ((await idb.get("kv", "jobs")) || []);
    body = `<div class="list">${jobs.map(jobCard).join("") || '<div class="muted">No jobs.</div>'}</div>`;
  }
  mount(layout({ title: "Jobs", backTo: false, body: `
    ${state.online ? `<label class="f" for="jobq">Find any open job</label><input type="search" id="jobq" placeholder="Job number, address, client or description" autocomplete="off">
      <div id="jobres"></div>` : ""}
    <div class="row" style="margin-top:10px">${tab("mine", "My jobs")}${tab("today", "Today")}${tab("week", "This week")}${tab("all", "All")}
      ${isSuper() && state.online ? '<div class="grow"></div><a class="btn small ghost" href="#/job-new">+ Job</a>' : ""}</div>
    <div id="jobbody">${body}</div>
    ${!state.online ? '<div class="notice">Offline: showing the jobs saved on this phone. Search needs signal.</div>' : ""}` }), (el) => {
    const q = el.querySelector("#jobq");
    if (!q) return;
    const res = el.querySelector("#jobres"), main = el.querySelector("#jobbody");
    let timer, seq = 0;
    q.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const text = q.value.trim(), my = ++seq;
        main.classList.toggle("hidden", text.length >= 2);
        if (text.length < 2) { res.innerHTML = ""; return; }
        try {
          const found = await api(`/api/jobs/search?q=${encodeURIComponent(text)}`);
          if (my !== seq) return;
          res.innerHTML = found.length ? `${isSuper() ? "" : '<p class="muted small">Opening a job that isn\'t yours adds you to its crew in this app (not in ServiceM8).</p>'}
            <div class="list">${found.map((j) => `<button class="card link block" data-id="${j.id}" data-mine="${j.mine ? 1 : 0}" style="text-align:left;width:100%;font:inherit;color:inherit"><div class="row"><div class="grow">
              <div class="title">${esc(j.title)}</div><div class="muted">${esc(j.address)}${j.job_number ? " · #" + esc(j.job_number) : ""}${j.client ? " · " + esc(j.client) : ""}</div></div>
              ${j.in_my_queue ? '<span class="chip">Your queue</span>' : j.mine ? '<span class="chip">Yours</span>' : ""}</div></button>`).join("")}</div>`
            : '<div class="muted">No open jobs match.</div>';
          res.querySelectorAll("button[data-id]").forEach((b) => b.onclick = async () => {
            try {
              if (b.dataset.mine !== "1" && !isSuper()) await api(`/api/jobs/${b.dataset.id}/join`, { method: "POST" });
              go(`#/job/${b.dataset.id}`);
            } catch (e) { toast(e.message, 5000); }
          });
        } catch (e) { if (my === seq) res.innerHTML = `<div class="err">${esc(e.message)}</div>`; }
      }, 300);
    });
  });
});

function needsCard(j, tt, take5, sup) {
  const sw = j.swms || { items: [], has_swms: false, ready: false };
  const swRows = sw.items.map((it) => {
    let chip;
    if (!it.approved) chip = '<span class="chip amber">Not approved yet</span>';
    else if (!it.i_signed && (it.crew || []).some((c) => c.user_id === state.me.id)) chip = `<span class="chip ${it.resign ? "red" : "amber"}">${it.resign ? "Changed: sign again" : "Sign it"}</span>`;
    else if (it.blocked_by_photos && it.blocked_by_photos.length) chip = '<span class="chip red">Start photo needed</span>';
    else chip = `<span class="chip ${it.all_signed ? "green" : "amber"}">${it.signed_count} of ${(it.crew || []).length} signed</span>`;
    return `<a class="card link" href="#/job/${j.id}/swms/${it.swms_id}"><div class="row"><div class="grow"><b>SWMS ${esc(it.number)}${it.version ? " v" + it.version : ""}</b>
      <div class="muted small">${esc(it.title)}</div>${it.pending ? '<div class="small" style="color:var(--amber);font-weight:600">Change waiting for approval: some steps on hold</div>' : ""}</div>${chip}</div></a>`;
  }).join("");
  return `<section class="card"><div class="title">What this job needs</div>
    ${tt ? `<div class="muted small">Task: ${esc(tt.name)}${tt.guessed ? " (guessed from the job description)" : ""}</div>` : ""}
    ${j.needs && j.needs.swms_required ? `<p class="err">${esc(j.needs.reasons[0])} Don't start until a SWMS is approved and signed.</p>` : ""}
    ${swRows ? `<div class="list" style="margin-top:8px">${swRows}</div>` : ""}
    ${sw.has_swms ? `<div class="row" style="margin-top:6px"><div class="grow">Take 5</div><span class="chip">Not needed, SWMS in place</span></div>
      ${sw.ready ? '<div class="small" style="margin-top:6px;font-weight:600;color:var(--green)">Ready: everyone has signed</div>' : '<div class="small" style="margin-top:6px;font-weight:600;color:var(--amber)">Work can\'t start until everyone has signed and the start photos are in.</div>'}`
      : `<div class="row" style="margin-top:6px"><div class="grow">Take 5</div>${statusChip(take5.code)}</div>
      <a class="btn block" style="margin-top:8px" href="#/take5/new" id="t5">Start Take 5 for this job</a>`}
    ${sup && state.online ? `<div class="row wrap" style="margin-top:8px"><a class="btn small secondary grow" href="#/swms-new?job=${j.id}">Write a SWMS</a>
      <button class="btn small secondary grow" id="linksw">Use an existing SWMS</button></div><div id="linkbox"></div>` : ""}</section>`;
}

function emergencyCard(j) {
  const e = j.emergency || {};
  return `<section class="card emergency"><div class="title">Emergency card</div>
    <div class="kv" style="margin:8px 0"><b>Site</b><span>${esc(e.address || j.address)}</span>
    <b>Nearest hospital</b><span>${esc(e.nearest_hospital || "Not set. Ask your supervisor.")}</span>
    <b>Contact</b><span>${esc(e.contact || "Your supervisor")}</span></div>
    <a class="btn call000" href="tel:000">${icons.phone} Call 000</a>
    <div class="muted small" style="margin-top:6px">Works offline once the job is opened.</div></section>`;
}

function checkinCard(j, ci) {
  if (!state.online) return `<section class="card"><div class="title">Lone-worker check-in</div><p class="muted">Needs signal to start or check in.</p></section>`;
  if (!ci) return `<section class="card"><div class="title">Lone-worker check-in</div>
    <p class="muted">Working alone? Start a timer. If you miss a check-in, supervisors are alerted by app and SMS with your last position, then all staff by SMS.</p>
    <div class="row"><select id="ivl" class="grow"><option value="10">Every 10 minutes</option><option value="30">Every 30 minutes</option><option value="60" selected>Every 60 minutes</option><option value="90">Every 90 minutes</option><option value="120">Every 2 hours</option></select>
    <button class="btn" id="startci">Start</button></div></section>`;
  const due = new Date(ci.next_due_at);
  const alerting = ci.alert_state === "alerting";
  return `<section class="card ${alerting ? "red" : ""}"><div class="title">Lone-worker check-in</div>
    <p>Every ${ci.interval_minutes} minutes. Next check-in <b id="due">${fmtTime(ci.next_due_at)}</b> <span id="left" class="muted"></span>. Your position is shared with your supervisor.</p>
    ${alerting ? '<p class="err">You missed a check-in. Tap I am OK now.</p>' : ""}
    <button class="btn big" id="ok" style="background:var(--green);border-color:var(--green)">I am OK</button>
    <button class="btn ghost block" id="endci">Stop the timer</button>
    <div class="muted small">No signal means alerts may be late, but the server still alerts your supervisor if you miss a check-in.</div></section>`;
}

route("/job/(\\d+)", async (id) => {
  let j;
  if (state.online) j = await api(`/api/jobs/${id}`);
  else j = ((await idb.get("kv", "jobs")) || []).find((x) => String(x.id) === id);
  if (!j) throw new Error("This job isn't saved on this phone. Open it once with signal.");
  const sup = isSuper();
  const tt = j.task_type;
  const take5 = j.take5 || { code: "needed" };
  mount(layout({ title: "Job", body: `
    <div><h2>${esc(j.title)}</h2><div class="muted">${esc(j.address)}. ${j.scheduled_start ? fmtDate(j.scheduled_start) + "." : ""} ${j.from_servicem8 ? "From ServiceM8" : "Made in the app"}${j.job_number ? ` #${esc(j.job_number)}` : ""}.</div></div>
    ${j.stop_work ? `<div class="card red"><div class="title">STOP WORK</div><p>${esc(j.stop_work_reason || "")}</p>
      ${sup && state.online ? '<label class="f" for="clrnote">What was checked before restarting?</label><textarea id="clrnote"></textarea><button class="btn block" id="clr" style="margin-top:8px">Clear stop work</button>' : "<p>Don't continue until a supervisor clears it.</p>"}</div>` : ""}
    ${needsCard(j, tt, take5, sup)}
    ${emergencyCard(j)}
    <div id="ci">${checkinCard(j, j.my_checkin)}</div>
    ${j.forms && j.forms.length ? `<h3>Safety forms for this job (${j.forms.length})</h3><div class="list">${j.forms.map((f) => `<a class="card link" href="${f.url || `#/${f.type}/${f.id}`}">
      <div class="row"><div class="grow"><div class="title">${esc(f.title)}</div><div class="muted small">${esc(f.who)}${f.at ? ", " + fmtDate(f.at) : ""}</div></div>${statusChip(f.status)}</div></a>`).join("")}</div>` : ""}
    ${(j.forms_needed || []).length ? `<h3>Forms this job needs</h3><div class="list">${j.forms_needed.map((f) => `<a class="card link" href="${f.submission_id && f.state !== "missing" ? "#/form/" + f.submission_id : `#/fill/${f.template_id}?job=${j.id}`}">
      <div class="row"><div class="grow title">${esc(f.name)}</div>${statusChip(f.state)}</div></a>`).join("")}</div>` : ""}
    ${state.online ? `<div class="row wrap"><a class="btn secondary grow" href="#/fill?job=${j.id}">Fill in a form</a>
      <a class="btn secondary grow" href="/api/jobs/${j.id}/pack.pdf" target="_blank" rel="noopener">Job pack PDF</a>
      ${sup && j.from_servicem8 ? '<button class="btn ghost grow" id="packsend">Attach pack to ServiceM8</button>' : ""}</div>` : ""}
    ${j.crew && j.crew.length ? `<div class="muted small">Crew: ${esc(j.crew.join(", "))}</div>` : ""}
    <div class="row"><a class="btn secondary grow" href="#/incident/new/hazard?job=${j.id}">Report incident</a>
      <a class="btn danger grow" href="#/incident/new/hazard?job=${j.id}&stop=1">Stop work</a></div>
    ${sup && state.online ? `<details class="card"><summary class="title">Supervisor: edit job safety details</summary>
      <label class="f" for="hosp">Nearest hospital</label><input id="hosp" type="text" value="${esc(j.emergency.nearest_hospital || "")}">
      <label class="f" for="cont">Emergency contact</label><input id="cont" type="text" value="${esc(j.emergency.contact || "")}">
      <label class="f" for="ttsel">Task type</label><select id="ttsel"><option value="">Guess from the description</option></select>
      <button class="btn block" id="savejob" style="margin-top:8px">Save</button></details>` : ""}` }), async (el) => {
    const t5 = el.querySelector("#t5");
    if (t5) t5.addEventListener("click", () => {
      sessionStorage.setItem("take5-prefill", JSON.stringify({ job_id: j.id, task_type_id: tt ? tt.id : null }));
    });
    const ps = el.querySelector("#packsend");
    if (ps) ps.onclick = async () => { try { await api(`/api/jobs/${j.id}/pack/send`, { method: "POST" }); toast("Queued for ServiceM8"); } catch (e) { toast(e.message); } };
    const linksw = el.querySelector("#linksw");
    if (linksw) linksw.onclick = async () => {
      const list = await api(`/api/swms?status=approved${tt ? "&task_type_id=" + tt.id : ""}`);
      const all = list.length ? list : await api("/api/swms?status=approved");
      const box = el.querySelector("#linkbox");
      box.innerHTML = `<div class="list" style="margin-top:8px">${all.map((s) => `<div class="row"><span class="grow"><b>${esc(s.number)}</b> ${esc(s.title)}<span class="muted small"> · used on ${s.used_on_jobs}</span></span>
        <button class="btn small" data-link="${s.swms_id}">Use</button></div>`).join("") || '<div class="muted">No approved SWMS yet. Write one.</div>'}</div>`;
      box.querySelectorAll("[data-link]").forEach((b) => b.onclick = async () => {
        try { await api(`/api/swms/${b.dataset.link}/jobs`, { method: "POST", body: { job_id: j.id } }); toast("SWMS linked. The crew has been asked to sign."); go(`#/job/${id}`); }
        catch (e) { toast(e.message); }
      });
    };
    const clr = el.querySelector("#clr");
    if (clr) clr.onclick = async () => {
      try { await api(`/api/jobs/${id}/clear-stop`, { method: "POST", body: { note: el.querySelector("#clrnote").value } }); toast("Stop work cleared"); go(`#/job/${id}`); }
      catch (e) { toast(e.message); }
    };
    const start = el.querySelector("#startci");
    if (start) start.onclick = async () => {
      const pos = await getPosition(5000);
      await api("/api/checkins/start", { method: "POST", body: { job_id: j.id, interval_minutes: Number(el.querySelector("#ivl").value), lat: pos && pos.lat, lng: pos && pos.lng } });
      toast("Check-in timer started"); go(`#/job/${id}`);
    };
    const ci = j.my_checkin;
    const ok = el.querySelector("#ok");
    if (ok) ok.onclick = async () => {
      const pos = await getPosition(5000);
      await api(`/api/checkins/${ci.id}/ok`, { method: "POST", body: { lat: pos && pos.lat, lng: pos && pos.lng } });
      toast("Checked in"); go(`#/job/${id}`);
    };
    const end = el.querySelector("#endci");
    if (end) end.onclick = async () => { await api(`/api/checkins/${ci.id}/end`, { method: "POST" }); toast("Timer stopped"); go(`#/job/${id}`); };
    if (ci) {
      const left = el.querySelector("#left");
      const tick = () => {
        if (!document.body.contains(left)) return clearInterval(timer);
        const m = Math.round((new Date(ci.next_due_at) - Date.now()) / 60000);
        left.textContent = m >= 0 ? `(in ${m} min)` : `(${-m} min overdue)`;
      };
      const timer = setInterval(tick, 15000); tick();
    }
    const sel = el.querySelector("#ttsel");
    if (sel) {
      const lib = (await idb.get("kv", "library")) || { task_types: [] };
      sel.innerHTML += lib.task_types.map((t) => `<option value="${t.id}" ${tt && !tt.guessed && tt.id === t.id ? "selected" : ""}>${esc(t.name)}</option>`).join("");
      el.querySelector("#savejob").onclick = async () => {
        const body = { nearest_hospital: el.querySelector("#hosp").value, emergency_contact: el.querySelector("#cont").value };
        if (sel.value) body.task_type_id = Number(sel.value);
        try { await api(`/api/jobs/${id}`, { method: "PATCH", body }); toast("Saved"); go(`#/job/${id}`); } catch (e) { toast(e.message); }
      };
    }
  });
});

route("/job-new", async () => {
  const staff = await api("/api/users/staff");
  const lib = (await idb.get("kv", "library")) || { task_types: [] };
  mount(layout({ title: "New job (not in ServiceM8)", body: `
    <label class="f" for="t">Job title</label><input id="t" type="text">
    <label class="f" for="a">Address</label><input id="a" type="text">
    <label class="f" for="w">When</label><input id="w" type="datetime-local">
    <label class="f" for="tt">Task type</label><select id="tt"><option value="">Not sure</option>${lib.task_types.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}</select>
    <div class="f">Crew</div><div class="list">${staff.map((s) => `<label class="check"><input type="checkbox" value="${s.id}"><span class="t">${esc(s.name)}</span></label>`).join("")}</div>
    <button class="btn big" id="save">Create job</button>` }), (el) => {
    el.querySelector("#save").onclick = async () => {
      const w = el.querySelector("#w").value;
      try {
        const j = await api("/api/jobs", { method: "POST", body: { title: el.querySelector("#t").value, address: el.querySelector("#a").value,
          scheduled_start: w ? new Date(w).toISOString() : null, task_type_id: el.querySelector("#tt").value ? Number(el.querySelector("#tt").value) : null,
          crew_user_ids: [...el.querySelectorAll(".check input:checked")].map((c) => Number(c.value)) } });
        go(`#/job/${j.id}`);
      } catch (e) { toast(e.message); }
    };
  });
}, { online: true });

route("/checkins", async () => {
  const list = await api("/api/checkins/active");
  mount(layout({ title: "Lone-worker check-ins", body: `<div class="list">${list.map((c) => `<div class="card ${c.alert_state === "alerting" ? "red" : ""}">
      <div class="title">${esc(c.user)}${c.alert_state === "alerting" ? " · MISSED CHECK-IN" : ""}</div>
      <div class="muted">${esc(c.job || "No job")}${c.address ? ", " + esc(c.address) : ""}. Next due ${fmtTime(c.next_due_at)}.</div>
      ${c.last_position ? `<a href="https://maps.google.com/?q=${c.last_position[0]},${c.last_position[1]}" target="_blank" rel="noopener">Last position on a map</a>` : ""}
      ${c.alert_state === "alerting" ? `<button class="btn block danger" data-ack="${c.id}" style="margin-top:8px">I'm on it</button>` : ""}
      ${c.alert_state === "acknowledged" ? '<span class="chip amber">Someone is on it</span>' : ""}</div>`).join("") || '<div class="muted">No timers running.</div>'}</div>` }), (el) => {
    el.querySelectorAll("[data-ack]").forEach((b) => b.onclick = async () => { await api(`/api/checkins/${b.dataset.ack}/acknowledge`, { method: "POST" }); toast("Others have been told you're on it"); go("#/checkins"); });
  });
}, { online: true });
