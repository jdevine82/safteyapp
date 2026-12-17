// SWMS on a job: read, see what changed, add control photos, sign on; supervisor guest links.
// Also the public guest sign-on page (no login).
import { api } from "../api.js";
import { go, isSuper, layout, mount, route, state } from "../core.js";
import { bandChip, esc, fmtDate, getPosition, icons, signaturePad, takeAndUpload, toast } from "../ui.js";
import { planSvg, rescueHtml, roofReadHtml } from "./roof.js";
import { loadCfg, stepsReadHtml } from "./swms.js";

const TIMING = { before_start: "Before the job starts", before_step: "Before step", during: "Before the job is closed" };

route("/job/(\\d+)/swms/(\\d+)", async (jid, sid) => {
  const [job, status] = await Promise.all([api(`/api/jobs/${jid}`), api(`/api/swms/for-job/${jid}`)]);
  const it = status.items.find((x) => String(x.swms_id) === sid);
  if (!it) throw new Error("This SWMS isn't linked to this job.");
  const sup = isSuper();
  if (!it.approved) {
    return mount(layout({ title: "SWMS", body: `<div class="card amber"><div class="title">${esc(it.title)} isn't approved yet</div>
      <p>Workers can sign it once someone with the approval permission has approved it.</p></div>
      ${sup ? `<a class="btn block" href="#/swms/${sid}?job=${jid}">Open the draft</a>` : ""}` }));
  }
  const v = await api(`/api/swms/versions/${it.version_id}`);
  const cfg = await loadCfg();
  const roof = it.roof;
  const onHold = [...(it.pending ? it.pending.steps_on_hold : []), ...it.steps_on_hold_for_photos];
  const photoRows = it.photos.map((p) => `<div class="card ${p.done ? "green" : p.timing === "before_start" ? "red" : "amber"}">
    <div class="title">${esc(p.text)}</div><div class="muted small">${p.step ? `Step ${p.step}: ${esc(p.activity)} · ${esc(p.hazard)}` : "Working at heights: roof anchor"}</div>
    <div class="small" style="font-weight:600">${p.done ? (p.override ? `Overridden by supervisor: ${esc(p.override)}` : `${p.photos.length} photo${p.photos.length === 1 ? "" : "s"} added`) : `Photo due: ${TIMING[p.timing]}${p.timing === "before_step" ? " " + p.step : ""}`}</div>
    <div class="row wrap" style="margin-top:6px"><button class="btn small" data-ev="${esc(p.control_key)}">${icons.camera} ${p.done ? "Add another" : "Take photo"}</button>
      ${p.done && !p.override ? `<button class="btn small ghost" data-see="${esc(p.control_key)}">See photos</button>` : ""}
      ${sup && !p.done ? `<button class="btn small ghost" data-ovr="${esc(p.control_key)}">Override</button>` : ""}</div>
    <div data-pics="${esc(p.control_key)}" class="thumbs"></div></div>`).join("");
  const crew = (it.crew || []).map((c) => `<div class="row"><span class="grow">${esc(c.name)}</span>${c.signed ? '<span class="chip green">Signed</span>' : '<span class="chip amber">Not signed</span>'}</div>`).join("");
  const guests = (it.guests || []).map((g) => `<div class="row"><span class="grow">${esc(g.name)}, ${esc(g.company || "")}</span><span class="chip green">Guest signed</span></div>`).join("");
  mount(layout({ title: `SWMS ${it.number} v${it.version}`, body: `
    <div><h2>${esc(it.title)}</h2><div class="muted">${esc(job.title)}, ${esc(job.address)}</div></div>
    ${it.resign ? `<div class="card red"><div class="title">This SWMS has changed. Read what changed and sign again.</div>
      ${v.revision ? `<p><b>${esc(v.revision.reason_label)}:</b> ${esc(v.revision.note || "")}</p>` : ""}<div class="muted small">Changed steps are marked in blue below.</div></div>` : ""}
    ${it.pending ? `<div class="card amber"><div class="title">A change is waiting for approval</div><p>Step${it.pending.steps_on_hold.length === 1 ? "" : "s"} ${it.pending.steps_on_hold.join(", ") || "-"} ${it.pending.steps_on_hold.length === 1 ? "is" : "are"} on hold. Don't do ${it.pending.steps_on_hold.length === 1 ? "it" : "them"} until the new version is approved.</p></div>` : ""}
    ${it.blocked_by_photos.length ? `<div class="card red"><div class="title">Work can't start yet</div><p>${it.blocked_by_photos.length} control photo${it.blocked_by_photos.length === 1 ? " is" : "s are"} needed before the job starts.</p></div>` : ""}
    ${roof && roof.blockers.length ? `<div class="card red"><div class="title">Roof work can't start yet</div><ul>${roof.blockers.map((b) => `<li>${esc(b)}</li>`).join("")}</ul></div>` : ""}
    ${roof ? `<section class="card"><div class="title">Working at heights certificates</div>
      ${roof.people.map((x) => `<div class="row"><span class="grow">${esc(x.name)}</span>${x.cert ? '<span class="chip green">On file</span>' : '<span class="chip red">Missing</span>'}</div>`).join("")}
      ${roof.guests.map((g) => `<div class="row"><span class="grow">${esc(g.name)}, ${esc(g.company || "")} (guest)</span>${g.checked ? '<span class="chip green">Checked</span>' : `<span class="chip amber">To check</span>${sup ? ` <button class="btn small" data-cert="${g.signon_id}">Check</button>` : ""}`}</div><div data-certbox="${g.signon_id}"></div>`).join("")}
      ${sup ? '<a class="btn small secondary" href="#/licences" style="margin-top:6px">Licence register</a>' : ""}</section>` : ""}
    <section class="card"><div class="row"><div class="title grow">Sign-on</div><span class="chip ${it.all_signed ? "green" : "amber"}">${it.signed_count} of ${(it.crew || []).length} crew</span></div>${crew}${guests}</section>
    ${(it.competency_warnings || []).length ? `<section class="card amber"><div class="title">Competency gaps</div><p class="small">These crew aren't signed off for equipment or procedures this SWMS relies on.</p>
      ${it.competency_warnings.map((w) => `<div class="row"><span class="grow">${esc(w.name)}: ${esc(w.item)}</span><span class="chip amber">${esc(w.label)}</span></div>`).join("")}
      <a class="btn small secondary" href="#/competency/register" style="margin-top:6px">Competency register</a></section>` : ""}
    ${roof && v.roof ? `<h3>Working at heights</h3>${roofReadHtml(v.roof, cfg.roof, job.address)}${roof.harness ? `<a class="btn secondary block" href="#/job/${jid}">Start the check-in timer on the job</a>` : ""}` : ""}
    <h3>Job steps</h3>${stepsReadHtml(v, { onHold })}
    ${it.photos.length ? `<h3>Control photos</h3><div class="list">${photoRows}</div><div class="muted small">Photos come from the camera, with the time, job and your position.</div>` : ""}
    ${it.i_signed ? '<div class="card green"><div class="title">You have signed this version</div></div>' : `<section class="card"><div class="title">Sign on</div>
      <p>${esc(cfg.swms_sign_statement)}</p>
      ${roof && !roof.i_have_cert ? '<div class="notice">You need a working at heights certificate on file before you can sign. <a href="#/licences">Add it under your licences</a>.</div>' : ""}
      ${roof ? '<label class="check"><input type="checkbox" id="roofread"><span class="t">I have read the roof plan' + (roof.harness ? " and the rescue plan" : "") + "</span></label>" : ""}
      <canvas class="sigpad" id="pad" aria-label="Sign here with your finger"></canvas>
      <div class="row" style="margin-top:6px"><button class="btn small ghost" id="clr">Clear</button><div class="grow"></div></div>
      <button class="btn big" id="sign" style="margin-top:8px">I have read it: sign</button></section>`}
    <div class="row"><a class="btn secondary grow" href="/api/swms/versions/${v.id}/pdf?job_id=${jid}" target="_blank" rel="noopener">PDF</a>
      ${sup ? `<a class="btn secondary grow" href="#/swms-revise/${sid}?job=${jid}">Job has changed</a>` : '<button class="btn secondary grow" id="askrev">Ask for a revision</button>'}</div>
    ${sup ? `<details class="card" id="gl"><summary class="title">Guest sign-on link or QR code</summary>
      <p class="muted small">For subcontractors, labour hire and visitors. They see this SWMS only, enter their name, company and phone, and sign. The link ends when the job closes.</p>
      <button class="btn block" id="mkg">Make a new link</button><div id="gout"></div><div id="glist" class="list" style="margin-top:8px"></div></details>` : ""}` }), (el) => {
    const pad = el.querySelector("#pad") ? signaturePad(el.querySelector("#pad")) : null;
    if (pad) {
      el.querySelector("#clr").onclick = () => pad.clear();
      el.querySelector("#sign").onclick = async () => {
        if (pad.isEmpty()) return toast("Sign in the box with your finger first.");
        const pos = await getPosition(4000);
        try {
          await api(`/api/swms/${sid}/sign`, { method: "POST", body: { job_id: Number(jid), version_id: it.version_id, png: pad.toDataURL(), lat: pos && pos.lat, lng: pos && pos.lng, roof_read: !!(el.querySelector("#roofread") && el.querySelector("#roofread").checked) } });
          toast("Signed"); go(`#/job/${jid}/swms/${sid}`);
        } catch (e) { toast(e.message, 6000); if (e.status === 409) go(`#/job/${jid}/swms/${sid}`); }
      };
    }
    el.querySelectorAll("[data-ev]").forEach((b) => b.onclick = async () => {
      try {
        const id = await takeAndUpload({ evidence: true });
        if (!id) return;
        await api(`/api/swms/evidence/${jid}`, { method: "POST", body: { control_key: b.dataset.ev, photo_id: id } });
        toast("Photo added"); go(`#/job/${jid}/swms/${sid}`);
      } catch (e) { toast(e.message, 5000); }
    });
    el.querySelectorAll("[data-see]").forEach((b) => b.onclick = async () => {
      const list = await api(`/api/swms/evidence/${jid}/${b.dataset.see}`);
      el.querySelector(`[data-pics="${b.dataset.see}"]`).innerHTML = list.filter((x) => x.url).map((x) => `<img src="${esc(x.url)}" alt="Control photo by ${esc(x.by)}">`).join("");
    });
    el.querySelectorAll("[data-ovr]").forEach((b) => b.onclick = async () => {
      const box = el.querySelector(`[data-pics="${b.dataset.ovr}"]`);
      box.innerHTML = `<div class="grow"><textarea placeholder="Why can't the photo be taken? This is logged and shows on the dashboard." style="min-height:64px"></textarea>
        <button class="btn small danger" style="margin-top:6px">Override</button></div>`;
      box.querySelector("button").onclick = async () => {
        try { await api(`/api/swms/evidence/${jid}`, { method: "POST", body: { control_key: b.dataset.ovr, override_reason: box.querySelector("textarea").value } }); go(`#/job/${jid}/swms/${sid}`); }
        catch (e) { toast(e.message); }
      };
    });
    el.querySelectorAll("[data-cert]").forEach((b) => b.onclick = async () => {
      const id = b.dataset.cert, box = el.querySelector(`[data-certbox="${id}"]`);
      try {
        const c = await api(`/api/swms/signons/${id}/cert`);
        box.innerHTML = `<div class="card"><img src="${esc(c.url)}" alt="Working at heights certificate for ${esc(c.name)}" style="max-width:100%;border-radius:8px">
          <p class="small">Check the name matches, it's a working at heights unit (e.g. RIIWHS204E) and it looks genuine.</p>
          <button class="btn block">It's valid: mark as checked</button></div>`;
        box.querySelector("button").onclick = async () => { await api(`/api/swms/signons/${id}/cert-check`, { method: "POST" }); toast("Certificate checked"); go(`#/job/${jid}/swms/${sid}`); };
      } catch (e) { toast(e.message); }
    });
    const ask = el.querySelector("#askrev");
    if (ask) ask.onclick = () => {
      ask.outerHTML = `<div class="card grow"><label class="f" for="rq">What has changed on the job?</label><textarea id="rq" style="min-height:64px"></textarea><button class="btn block" id="rqs" style="margin-top:6px">Tell my supervisor</button></div>`;
      el.querySelector("#rqs").onclick = async () => {
        try { await api(`/api/swms/${sid}/revision-request`, { method: "POST", body: { job_id: Number(jid), note: el.querySelector("#rq").value } }); toast("Your supervisor has been told"); }
        catch (e) { toast(e.message); }
      };
    };
    const gl = el.querySelector("#gl");
    if (gl) {
      const list = async () => {
        const links = await api(`/api/swms/${sid}/guest-links?job_id=${jid}`);
        el.querySelector("#glist").innerHTML = links.map((l) => `<div class="row"><span class="grow small">Made ${fmtDate(l.created_at)} · ${l.signed} signed · ${l.active ? "active until " + fmtDate(l.expires_at, false) : l.cancelled ? "cancelled" : "expired"}</span>
          ${l.active ? `<button class="btn small ghost" data-cancel="${l.id}">Cancel</button>` : ""}</div>`).join("");
        el.querySelectorAll("[data-cancel]").forEach((b) => b.onclick = async () => { await api(`/api/swms/guest-links/${b.dataset.cancel}/cancel`, { method: "POST" }); toast("Link cancelled"); list(); });
      };
      gl.addEventListener("toggle", () => { if (gl.open) list(); });
      el.querySelector("#mkg").onclick = async () => {
        try {
          const g = await api(`/api/swms/${sid}/guest-links`, { method: "POST", body: { job_id: Number(jid) } });
          el.querySelector("#gout").innerHTML = `<div class="qr" style="margin-top:10px">${g.qr_svg}</div>
            <input type="text" readonly value="${esc(g.url)}" id="gurl" style="margin-top:6px"><button class="btn small secondary" id="copy" style="margin-top:6px">Copy link</button>
            <div class="muted small">Anyone with this link can sign on to this job until ${fmtDate(g.expires_at, false)} or until you cancel it.</div>`;
          el.querySelector("#copy").onclick = async () => { try { await navigator.clipboard.writeText(g.url); toast("Copied"); } catch (_) { el.querySelector("#gurl").select(); } };
          list();
        } catch (e) { toast(e.message); }
      };
    }
  });
}, { online: true });

// ---------------------------------------------------------------- public guest page
route("/guest/([A-Za-z0-9_-]+)", async (token) => {
  let g;
  try { g = await api(`/api/guest/${token}`); }
  catch (e) {
    return mount(layout({ title: "SWMS sign-on", nav: false, backTo: false, body: `<div class="card red"><div class="title">Link not working</div><p>${esc(e.message)}</p></div>` }));
  }
  mount(layout({ title: `${g.business || "SWMS"} sign-on`, nav: false, backTo: false, body: `
    <div><h2>${esc(g.title)}</h2><div class="muted">${esc(g.number)} version ${g.version} · ${esc(g.job)}, ${esc(g.address)}</div></div>
    ${g.revision ? `<div class="card amber"><div class="title">Changed: ${esc(g.revision.reason)}</div><p>${esc(g.revision.note || "")}</p></div>` : ""}
    ${g.high_risk_categories.length ? `<div class="card"><div class="title">High-risk work</div><ul>${g.high_risk_categories.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></div>` : ""}
    ${g.ppe.length ? `<div class="card"><div class="title">PPE you must wear</div><p>${esc(g.ppe.join(", "))}</p></div>` : ""}
    <details class="card"><summary class="title">Site details and emergency arrangements</summary><div class="kv" style="margin-top:8px">${g.site_factors.map((f) => `<b>${esc(f.label)}</b><span>${esc(f.value || "-")}</span>`).join("")}</div></details>
    ${g.roof ? `<h3>Working at heights</h3>
      ${g.roof.plan_url ? `<section class="card"><div class="title">Roof plan</div><div class="plan"><img src="${esc(g.roof.plan_url)}" alt="Roof plan">${planSvg(g.roof)}</div>
        <div class="muted small">A access · N anchor · S skylight · X no-go zone · R rescue point</div></section>` : ""}
      <section class="card"><div class="title">Fall prevention</div><p><b>${esc(g.roof.fall)}</b></p>${g.roof.anchors.length ? `<ol>${g.roof.anchors.map((a) => `<li>${esc(a)}</li>`).join("")}</ol>` : ""}</section>
      ${g.roof.rescue ? rescueHtml(g.roof.rescue, g.address) : ""}` : ""}
    <h3>Job steps</h3>
    ${g.steps.map((s, i) => `<section class="card ${s.changed && g.revision ? "changed" : ""}"><div class="title">${i + 1}. ${esc(s.activity)}</div>
      ${s.hazards.map((h) => `<div style="margin-top:8px"><div class="row"><b class="grow">${esc(h.name)}</b>${bandChip(h.after, "Risk ")}</div><ul>${h.controls.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></div>`).join("")}</section>`).join("")}
    <section class="card"><div class="title">Sign on</div><p>${esc(g.statement)}</p>
      <label class="f" for="n">Your name</label><input id="n" type="text" autocomplete="name">
      <label class="f" for="c">Company</label><input id="c" type="text" autocomplete="organization">
      <label class="f" for="p">Mobile number</label><input id="p" type="tel" autocomplete="tel">
      ${g.needs_licence ? '<label class="f" for="l">Licence number</label><input id="l" type="text">' : ""}
      ${g.roof ? `<div class="f">Working at heights certificate</div><p class="small muted">Take a photo of your certificate or statement of attainment. The supervisor checks it.</p>
        <button class="btn secondary block" id="cert" type="button">Photo of my certificate</button><div id="certok"></div>
        <label class="check" style="margin-top:8px"><input type="checkbox" id="roofread"><span class="t">I have read the roof plan${g.roof.rescue ? " and the rescue plan" : ""}</span></label>` : ""}
      <div class="f">Signature</div><canvas class="sigpad" id="pad" aria-label="Sign here with your finger"></canvas>
      <div class="row" style="margin-top:6px"><button class="btn small ghost" id="clr">Clear</button></div>
      <button class="btn big" id="sign" style="margin-top:8px">I have read it: sign</button></section>` }), (el) => {
    const pad = signaturePad(el.querySelector("#pad"));
    el.querySelector("#clr").onclick = () => pad.clear();
    let certId = null;
    const cb = el.querySelector("#cert");
    if (cb) cb.onclick = async () => {
      const { pickPhoto, compressImage } = await import("../ui.js");
      const f = await pickPhoto({ gallery: true });
      if (!f) return;
      const fd = new FormData();
      fd.append("file", await compressImage(f), "cert.jpg");
      try { certId = (await api(`/api/guest/${token}/cert`, { method: "POST", form: fd })).id; el.querySelector("#certok").innerHTML = '<span class="chip green">Certificate photo added</span>'; }
      catch (e) { toast(e.message, 5000); }
    };
    el.querySelector("#sign").onclick = async () => {
      if (pad.isEmpty()) return toast("Sign in the box with your finger first.");
      try {
        const r = await api(`/api/guest/${token}/sign`, { method: "POST", body: { name: el.querySelector("#n").value, company: el.querySelector("#c").value,
          phone: el.querySelector("#p").value, licence_number: el.querySelector("#l") ? el.querySelector("#l").value : null, png: pad.toDataURL(),
          cert_file_id: certId, roof_read: !!(el.querySelector("#roofread") && el.querySelector("#roofread").checked) } });
        mount(layout({ title: "Signed", nav: false, backTo: false, body: `<div class="card green"><div class="title">Thanks, you're signed on</div><p>${esc(r.message)}</p>
          <p class="muted small">${esc(g.number)} v${g.version}, ${new Date().toLocaleString("en-AU", { timeZone: "Australia/Sydney" })}</p></div>` }));
      } catch (e) { toast(e.message, 6000); }
    };
  });
}, { public: true });
