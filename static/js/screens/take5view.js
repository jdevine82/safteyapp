import { api } from "../api.js";
import { go, isSuper, layout, mount, route, state } from "../core.js";
import { compressImage, esc, fmtDate, getPosition, icons, pickPhoto, riskChip, signaturePad, statusChip, toast } from "../ui.js";
import { flush, queue, savePhoto } from "../sync.js";

route("/take5/([0-9a-f-]{36})", async (id) => {
  const t = await api(`/api/take5/${id}`);
  const sup = isSuper();
  const awaiting = t.status === "awaiting_supervisor";
  const hz = t.hazards.map((h) => `<div class="card"><div class="row"><div class="title grow">${esc(h.name)}</div>${riskChip(h.residual_risk)}</div>
    <ul>${h.controls.map((c) => `<li>${esc(c.text)}${c.custom ? ' <span class="chip amber">not yet checked</span>' : ""}
      ${c.photo_required ? (c.photos.length ? `<div class="thumbs">${c.photos.map((p) => `<img src="${esc(p)}" alt="Control photo">`).join("")}</div>`
        : `<div><span class="chip amber">Photo still needed</span> ${t.user_id === state.me.id || sup ? `<button class="btn small" data-late="${c.id}">${icons.camera} Take photo</button>` : ""}</div>`) : ""}</li>`).join("")}</ul></div>`).join("");
  mount(layout({ title: `Take 5 T5-${t.number}`, body: `
    ${awaiting ? `<div class="card red"><div class="title">Waiting for a supervisor</div>
      <p>${t.decision === "stop" ? "Stop was chosen." : "The residual risk is high."} Don't start until a supervisor acknowledges it.</p></div>` : ""}
    <div class="row wrap">${statusChip(t.status)} ${riskChip(t.residual_risk)} ${t.needs_cosign ? '<span class="chip amber">Supervisor co-sign needed</span>' : ""}
      ${t.flagged_copy ? '<span class="chip amber">Flagged: same as last, very quick</span>' : ""}</div>
    <div class="card kv"><b>Job</b><span>${esc(t.job || "-")}</span><b>Location</b><span>${esc(t.location || "-")}</span>
      <b>Task</b><span>${esc(t.task_type || "-")}</span><b>By</b><span>${esc(t.user)}</span>
      <b>Signed</b><span>${fmtDate(t.signed_at)}</span><b>Received</b><span>${fmtDate(t.received_at)}</span>
      <b>Different today</b><span>${esc(t.what_is_different)}</span></div>
    ${t.area_photos.length ? `<div class="thumbs">${t.area_photos.map((p) => `<img src="${esc(p)}" alt="Work area">`).join("")}</div>` : ""}
    <h3>Hazards and controls</h3>${hz}
    <h3>Signed by</h3><div class="card">${t.signatures.map((s) => `<div>${esc(s.name)}${s.note ? ` (${esc(s.note)})` : ""}, ${fmtDate(s.signed_at)}</div>`).join("")}</div>
    ${t.supervisor_ack ? `<div class="card green"><div class="title">Acknowledged by ${esc(t.supervisor_ack.by)}</div><p>${esc(t.supervisor_ack.note)}</p><div class="muted small">${fmtDate(t.supervisor_ack.at)}</div></div>` : ""}
    ${sup && awaiting ? `<div class="card"><label class="f" for="ack">What did you agree with the worker?</label><textarea id="ack"></textarea>
      <button class="btn block" id="ackbtn" style="margin-top:8px">Acknowledge</button></div>` : ""}
    ${sup && t.needs_cosign ? `<div class="card"><div class="title">Supervisor co-sign</div><canvas class="sigpad" id="pad"></canvas>
      <div class="row" style="margin-top:6px"><button class="btn small ghost" id="clr">Clear</button><div class="grow"></div><button class="btn small" id="cos">Co-sign</button></div></div>` : ""}
    <a class="btn secondary block" href="/api/take5/${t.id}/pdf" target="_blank" rel="noopener">Download PDF</a>` }), (el) => {
    const ack = el.querySelector("#ackbtn");
    if (ack) ack.onclick = async () => {
      try { await api(`/api/take5/${id}/acknowledge`, { method: "POST", body: { note: el.querySelector("#ack").value } }); toast("Acknowledged"); go(`#/take5/${id}`); }
      catch (e) { toast(e.message); }
    };
    const pad = el.querySelector("#pad");
    if (pad) {
      const p = signaturePad(pad);
      el.querySelector("#clr").onclick = () => p.clear();
      el.querySelector("#cos").onclick = async () => {
        if (p.isEmpty()) return toast("Sign first.");
        const pos = await getPosition(4000);
        try { await api(`/api/take5/${id}/cosign`, { method: "POST", body: { png: p.toDataURL(), lat: pos && pos.lat, lng: pos && pos.lng } }); toast("Co-signed"); go(`#/take5/${id}`); }
        catch (e) { toast(e.message); }
      };
    }
    el.querySelectorAll("[data-late]").forEach((b) => b.onclick = async () => {
      const f = await pickPhoto({ evidence: true });
      if (!f) return;
      const pos = (await getPosition(5000)) || {};
      const pid = await savePhoto(await compressImage(f), { kind: "evidence", lat: pos.lat, lng: pos.lng });
      await queue({ id: `cp-${pid}`, kind: "control-photo", take5_id: id, photos: [pid],
                    payload: { take5_control_id: Number(b.dataset.late), photo_id: pid }, label: `Photo for T5-${t.number}` });
      await flush();
      toast("Photo added");
      go(`#/take5/${id}`);
    });
  });
}, { online: true });

route("/take5-list/(mine|attention|all)", async (filter) => {
  const items = await api(`/api/take5?filter=${filter}`);
  const title = { mine: "My Take 5s", attention: "Take 5s needing a supervisor", all: "All Take 5s" }[filter];
  mount(layout({ title, body: `<div class="list">${items.map((t) => `<a class="card link" href="#/take5/${t.id}">
      <div class="row"><div class="grow"><div class="title">T5-${t.number} · ${esc(t.job || t.location || "")}</div>
      <div class="muted">${esc(t.user)}, ${fmtDate(t.received_at)}</div></div>${statusChip(t.status)}</div>
      ${t.needs_cosign ? '<span class="chip amber">Co-sign needed</span>' : ""}</a>`).join("") || '<div class="muted">Nothing here.</div>'}</div>` }));
}, { online: true });
