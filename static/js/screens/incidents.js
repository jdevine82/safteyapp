import { api } from "../api.js";
import { go, isSuper, layout, mount, query, route, state } from "../core.js";
import { compressImage, esc, fmtDate, getPosition, icons, pickPhoto, statusChip, toast } from "../ui.js";
import { idb } from "../idb.js";
import { photoURL, savePhoto } from "../sync.js";

const KINDS = { near_miss: "Near miss", injury: "Injury", damage: "Damage", hazard: "Hazard" };

route("/incident/new/(near_miss|injury|damage|hazard)", async (kind) => {
  const q = query();
  const quick = kind === "near_miss" && !q.get("full");
  const stop = q.get("stop") === "1";
  const jobs = state.online ? await api("/api/jobs?scope=week") : ((await idb.get("kv", "jobs")) || []);
  const f = { kind, job_id: q.get("job") ? Number(q.get("job")) : null, description: "", notifiable: null, stop_work: stop, photos: [], people: "" };
  const draw = async () => {
    const thumbs = await Promise.all(f.photos.map(async (id) => `<img src="${await photoURL(id)}" alt="Photo">`));
    const seg = (name, v, label) => `<button type="button" data-${name}="${v}" aria-pressed="${f[name] === v}">${label}</button>`;
    mount(layout({ title: quick ? "Report a near miss" : stop ? "Stop work" : "Report an incident", nav: false, body: `
      <div class="card red"><div class="title">Someone hurt or in danger?</div><p>Call 000 and tell your supervisor first. Then report here.</p>
        <a class="btn danger small" href="tel:000">${icons.phone} Call 000</a></div>
      ${quick ? "" : `<div class="f">What kind</div><div class="seg">${Object.entries(KINDS).map(([k, l]) => seg("kind", k, l)).join("")}</div>`}
      <label class="f" for="desc">What happened</label>
      <textarea id="desc" placeholder="${quick ? "For example: nearly tripped on leads across the ladder base" : "What happened, and what you did"}">${esc(f.description)}</textarea>
      <div class="muted small">Tap the microphone on your keyboard to speak.</div>
      <div class="row"><button class="btn secondary" id="snap">${icons.camera} Add photo</button></div>
      <div class="thumbs">${thumbs.join("")}</div>
      <label class="f" for="job">Job</label>
      <select id="job"><option value="">No job</option>${jobs.map((j) => `<option value="${j.id}" ${f.job_id === j.id ? "selected" : ""}>${esc(j.title)}, ${esc(j.address)}</option>`).join("")}</select>
      ${quick ? "" : `<label class="f" for="ppl">People involved (optional)</label><input id="ppl" type="text" value="${esc(f.people)}">
        <label class="check ${f.stop_work ? "on" : ""}"><input type="checkbox" id="stop" ${f.stop_work ? "checked" : ""}><span><span class="t">Stop work until checked</span><span class="s">Blocks the job until a supervisor clears it</span></span></label>`}
      <div class="card"><div class="title">Did someone die, get seriously hurt or ill, or was there a dangerous incident?</div>
        <div class="seg" style="margin-top:8px">${seg("notifiable", "yes", "Yes")}${seg("notifiable", "unsure", "Not sure")}${seg("notifiable", "no", "No")}</div></div>
      ${f.notifiable === "yes" || f.notifiable === "unsure" ? `<div class="card red"><div class="title">Do this now</div>
        <p>Look after the person and keep the area as it is until a supervisor says otherwise. Your supervisor must call SafeWork NSW now.</p>
        <a class="btn danger block" href="tel:131050">${icons.phone} Call SafeWork NSW: 13 10 50</a>
        <a class="btn danger block" href="tel:000" style="margin-top:8px">${icons.phone} Call 000</a></div>` : ""}
      <div class="notice">${quick ? "Your supervisor, an admin and the crew on this job are told." : "Your supervisor and an admin are notified straight away."}</div>
      ${quick ? '<a class="btn ghost" href="#/incident/new/near_miss?full=1">This was an injury or damage: use the full form</a>' : ""}`,
      footer: `<button class="btn primary" id="send" ${state.online ? "" : "disabled"}>${state.online ? (quick ? "Send near miss" : "Send report") : "Needs signal to send"}</button>` }), (el) => {
      const keep = () => {
        f.description = el.querySelector("#desc").value;
        f.job_id = el.querySelector("#job").value ? Number(el.querySelector("#job").value) : null;
        if (!quick) { f.people = el.querySelector("#ppl").value; f.stop_work = el.querySelector("#stop").checked; }
      };
      el.querySelectorAll("[data-kind]").forEach((b) => b.onclick = () => { keep(); f.kind = b.dataset.kind; draw(); });
      el.querySelectorAll("[data-notifiable]").forEach((b) => b.onclick = () => { keep(); f.notifiable = b.dataset.notifiable; draw(); });
      el.querySelector("#snap").onclick = async () => {
        keep();
        const file = await pickPhoto();
        if (!file) return;
        f.photos.push(await savePhoto(await compressImage(file), { kind: "photo" }));
        draw();
      };
      el.querySelector("#send").onclick = async () => {
        keep();
        if (f.description.trim().length < 3) return toast("Say what happened.");
        if (!f.notifiable) return toast("Answer the SafeWork question.");
        const btn = el.querySelector("#send"); btn.disabled = true;
        try {
          for (const pid of f.photos) {
            const rec = await idb.get("blobs", pid);
            const fd = new FormData(); fd.append("file", rec.blob, "photo.jpg"); fd.append("id", pid);
            await api("/api/uploads/photo", { method: "POST", form: fd });
            await idb.del("blobs", pid);
          }
          const pos = await getPosition(4000);
          const r = await api("/api/incidents", { method: "POST", body: { kind: f.kind, quick_form: quick, job_id: f.job_id,
            description: f.description, people_involved: f.people || null, notifiable: f.notifiable, stop_work: f.stop_work,
            photo_ids: f.photos, lat: pos && pos.lat, lng: pos && pos.lng } });
          toast("Report sent");
          go(`#/incident/${r.id}`);
        } catch (e) { toast(e.message, 5000); btn.disabled = false; }
      };
    });
  };
  draw();
});

route("/incident/(\\d+)", async (id) => {
  const i = await api(`/api/incidents/${id}`);
  const sup = isSuper();
  const staff = sup ? await api("/api/users/staff") : [];
  const nowLocal = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  mount(layout({ title: `${i.kind_label} INC-${i.id}`, body: `
    <div class="row wrap">${statusChip(i.status)} ${i.stop_work ? '<span class="chip red">Stop work</span>' : ""}
      ${i.notifiable !== "no" ? `<span class="chip red">Notifiable: ${i.notifiable === "yes" ? "yes" : "not sure"}</span>` : ""}</div>
    <div class="card kv"><b>Job</b><span>${esc(i.job ? `${i.job}, ${i.address}` : "No job")}</span><b>When</b><span>${fmtDate(i.occurred_at)}</span>
      <b>Reported by</b><span>${esc(i.reporter)}</span><b>What happened</b><span>${esc(i.description)}</span>
      ${i.people_involved ? `<b>People</b><span>${esc(i.people_involved)}</span>` : ""}</div>
    ${i.photos.length ? `<div class="thumbs">${i.photos.map((p) => `<img src="${esc(p)}" alt="Photo">`).join("")}</div>` : ""}
    ${i.safework ? `<div class="card green"><div class="title">SafeWork NSW called</div><p>${esc(i.safework.called_by)}, ${fmtDate(i.safework.called_at)}. Ref ${esc(i.safework.reference || "-")}</p>
      ${i.insurer_notified_at ? `<p>Insurer notified ${fmtDate(i.insurer_notified_at)}.</p>` : `<p class="err">Notify the workers compensation insurer by ${fmtDate(i.insurer_due_at)}.</p>
      ${sup ? '<button class="btn small" id="ins">Insurer notified</button>' : ""}`}</div>` : ""}
    ${sup && i.notifiable !== "no" && !i.safework ? `<details class="card" open><summary class="title">Record the call to SafeWork NSW</summary>
      <label class="f" for="swby">Who called</label><input id="swby" type="text" value="${esc(state.me.name)}">
      <label class="f" for="swat">When</label><input id="swat" type="datetime-local" value="${nowLocal}">
      <label class="f" for="swref">Reference number (if given)</label><input id="swref" type="text">
      <button class="btn block" id="sw" style="margin-top:8px">Save</button></details>` : ""}
    ${sup ? `<details class="card"><summary class="title">Investigation</summary>
      <label class="f" for="cause">Cause</label><textarea id="cause">${esc(i.cause || "")}</textarea>
      <label class="f" for="wit">Witnesses</label><textarea id="wit">${esc(i.witnesses || "")}</textarea>
      <label class="f" for="chg">What changed</label><textarea id="chg">${esc(i.what_changed || "")}</textarea>
      <label class="f" for="st">Status</label><select id="st">${["open", "investigating", "closed"].map((s) => `<option ${i.status === s ? "selected" : ""}>${s}</option>`).join("")}</select>
      <button class="btn block" id="inv" style="margin-top:8px">Save investigation</button></details>` : ""}
    <h3>Corrective actions</h3><div class="list">${i.actions.map((a) => `<div class="card"><div class="title">${esc(a.title)}</div>
      <div class="muted">${esc(a.owner || "")}, due ${esc(a.due_date || "-")} · ${esc(a.status)}</div></div>`).join("") || '<div class="muted">None yet.</div>'}</div>
    ${sup ? `<details class="card"><summary class="title">Add a corrective action</summary>
      <label class="f" for="at">Action</label><input id="at" type="text">
      <label class="f" for="ao">Owner</label><select id="ao">${staff.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("")}</select>
      <label class="f" for="ad">Due</label><input id="ad" type="date">
      <button class="btn block" id="addact" style="margin-top:8px">Add action</button></details>` : ""}
    <a class="btn secondary block" href="/api/incidents/${i.id}/pdf" target="_blank" rel="noopener">Download PDF</a>
    <div class="muted small">Reports can't be deleted. Changes are kept in the audit log.</div>` }), (el) => {
    const on = (sel, fn) => { const b = el.querySelector(sel); if (b) b.onclick = async () => { try { await fn(); go(`#/incident/${id}`); } catch (e) { toast(e.message); } }; };
    on("#sw", async () => api(`/api/incidents/${id}/safework-call`, { method: "POST", body: { called_by: el.querySelector("#swby").value,
      called_at: new Date(el.querySelector("#swat").value).toISOString(), reference: el.querySelector("#swref").value || null } }));
    on("#ins", async () => api(`/api/incidents/${id}/insurer-notified`, { method: "POST" }));
    on("#inv", async () => { await api(`/api/incidents/${id}`, { method: "PATCH", body: { cause: el.querySelector("#cause").value,
      witnesses: el.querySelector("#wit").value, what_changed: el.querySelector("#chg").value, status: el.querySelector("#st").value } }); toast("Saved"); });
    on("#addact", async () => { await api("/api/actions", { method: "POST", body: { title: el.querySelector("#at").value, owner_id: Number(el.querySelector("#ao").value),
      due_date: el.querySelector("#ad").value, source_type: "incident", source_id: String(i.id), job_id: i.job_id } }); toast("Action added"); });
  });
}, { online: true });

route("/incidents", async () => {
  const items = await api("/api/incidents");
  mount(layout({ title: "Incident register", body: `<div class="list">${items.map((i) => `<a class="card link" href="#/incident/${i.id}">
    <div class="row"><div class="grow"><div class="title">INC-${i.id} · ${esc(i.kind_label)}</div>
    <div class="muted">${esc(i.job || "No job")}, ${fmtDate(i.occurred_at)}, ${esc(i.reporter)}</div></div>${statusChip(i.status)}</div></a>`).join("") || '<div class="muted">No reports.</div>'}</div>` }));
}, { online: true });

route("/forms", async () => {
  const sup = isSuper();
  mount(layout({ title: "Forms", backTo: false, body: `
    <a class="btn big" href="#/take5/new">Start Take 5</a>
    <div class="list">
      <a class="card link" href="#/incident/new/near_miss"><div class="title">Report a near miss</div></a>
      <a class="card link" href="#/incident/new/hazard"><div class="title">Report an incident or hazard</div></a>
      <a class="card link" href="#/take5-list/mine"><div class="title">My Take 5s</div></a>
      <a class="card link" href="#/incidents"><div class="title">${sup ? "Incident register" : "My reports"}</div></a>
      <a class="card link" href="#/actions"><div class="title">Corrective actions</div></a>
      <a class="card link" href="#/swms"><div class="title">SWMS</div><div class="muted small">Read, sign${sup ? ", write and approve" : ""} safe work method statements</div></a>
      <a class="card link" href="#/fill"><div class="title">Fill in a form</div><div class="muted small">Pre-starts, toolbox talks, inspections and permits</div></a>
      <a class="card link" href="#/permits"><div class="title">Permits to work</div><div class="muted small">${sup ? "Issue and close permits" : "My permits"}</div></a>
      <a class="card link" href="#/forms-done"><div class="title">Completed forms</div></a>
      ${state.me.role === "admin" || state.me.can_approve_forms ? '<a class="card link" href="#/form-builder"><div class="title">Form builder</div><div class="muted small">Build and approve forms</div></a>' : ""}
      ${sup ? `<a class="card link" href="#/dashboard"><div class="title">Dashboard</div></a><a class="card link" href="#/take5-list/attention"><div class="title">Take 5s needing a supervisor</div></a>
        <a class="card link" href="#/take5-list/all"><div class="title">All Take 5s</div></a>
        <a class="card link" href="#/checkins"><div class="title">Lone-worker check-ins</div></a>` : ""}
    </div>
    ` }));
});
