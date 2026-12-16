// SOGs (standard operating guidelines): library, read and acknowledge, write and revise, approve and publish.
import { api } from "../api.js";
import { go, isSuper, layout, mount, query, route, state } from "../core.js";
import { esc, fmtDate, toast } from "../ui.js";

const STATUS = { draft: ["amber", "Draft"], submitted: ["amber", "Waiting for approval"], published: ["green", "Published"], superseded: ["", "Superseded"] };
const chip = (st) => `<span class="chip ${STATUS[st] ? STATUS[st][0] : ""}">${esc(STATUS[st] ? STATUS[st][1] : st)}</span>`;
const lines = (t) => t.split("\n").map((x) => x.trim()).filter(Boolean);

route("/sogs", async () => {
  const qp = query();
  const status = qp.get("status") || "published";
  const unread = qp.get("unread") === "1";
  const q = qp.get("q") || "";
  const canDraft = isSuper() || state.me.can_approve_sogs;
  let list = await api(`/api/sogs?status=${status}${q ? "&q=" + encodeURIComponent(q) : ""}`);
  if (unread) list = list.filter((s) => s.acknowledged === false);
  const tab = (st, u, label) => `<a class="btn small ${status === st && unread === u ? "" : "secondary"}" href="#/sogs?status=${st}${u ? "&unread=1" : ""}">${label}</a>`;
  mount(layout({ title: "SOGs", body: `
    <p class="muted small">Standard operating guidelines: the approved way to do routine tasks.</p>
    <div class="row wrap">${tab("published", false, "All")}${tab("published", true, "To read")}${canDraft ? tab("draft", false, "Drafts and approvals") : ""}</div>
    <form class="row" id="sf"><input id="q" type="search" placeholder="Search SOGs" value="${esc(q)}" class="grow"><button class="btn small">Search</button></form>
    ${isSuper() ? '<button class="btn block" id="new">+ New SOG</button>' : ""}
    <div class="list">${list.map((s) => `<a class="card link" href="#/${status === "published" ? "sog/" + s.id : "sog/v/" + s.version_id}">
      <div class="row"><div class="grow"><div class="title">${esc(s.title)}</div><div class="muted small">${esc(s.number)} · version ${s.version}${s.effective_date ? " · from " + fmtDate(s.effective_date, false) : ""}</div></div>
      ${status !== "published" ? chip(s.status) : s.acknowledged ? '<span class="chip green">Read</span>' : '<span class="chip amber">To read</span>'}</div></a>`).join("") || '<div class="muted">Nothing here.</div>'}</div>` }), (el) => {
    el.querySelector("#sf").onsubmit = (e) => { e.preventDefault(); go(`#/sogs?status=${status}&q=${encodeURIComponent(el.querySelector("#q").value)}`); };
    const nb = el.querySelector("#new");
    if (nb) nb.onclick = async () => {
      nb.outerHTML = `<div class="card"><label class="f" for="nt">SOG title</label><input id="nt" type="text" placeholder="e.g. Isolation and proving dead">
        <button class="btn block" id="mk" style="margin-top:8px">Start a draft</button></div>`;
      el.querySelector("#mk").onclick = async () => {
        try { const r = await api("/api/sogs", { method: "POST", body: { title: el.querySelector("#nt").value } }); go(`#/sog/v/${r.version_id}`); }
        catch (err) { toast(err.message, 5000); }
      };
    };
  });
}, { online: true });

route("/sog/(\\d+)", async (id) => { show(await api(`/api/sogs/${id}`)); }, { online: true });
route("/sog/v/(\\d+)", async (vid) => { show(await api(`/api/sogs/versions/${vid}`)); }, { online: true });

function show(v) {
  if (v.can.edit) return editor(v);
  return readView(v);
}

function readView(v) {
  mount(layout({ title: `${v.number} v${v.version}`, body: `
    <h2>${esc(v.title)}</h2>
    <div class="row wrap">${chip(v.status)}${v.effective_date ? `<span class="chip">From ${fmtDate(v.effective_date, false)}</span>` : ""}${v.version > 1 && !v.material ? '<span class="chip">Minor change</span>' : ""}</div>
    ${v.change_note && v.version > 1 ? `<div class="card blue"><div class="title">What changed in version ${v.version}</div><p>${esc(v.change_note)}</p></div>` : ""}
    ${v.can.approve_blocked ? `<div class="notice">${esc(v.can.approve_blocked)}</div>` : ""}
    <section class="card"><div class="title">Purpose</div><p style="white-space:pre-line">${esc(v.purpose)}</p>
      ${v.scope ? `<div class="title">Scope</div><p style="white-space:pre-line">${esc(v.scope)}</p>` : ""}</section>
    ${v.ppe.length || v.equipment.length ? `<section class="card kv">${v.ppe.length ? `<b>PPE</b><span>${esc(v.ppe.join(", "))}</span>` : ""}${v.equipment.length ? `<b>Equipment</b><span>${esc(v.equipment.join(", "))}</span>` : ""}</section>` : ""}
    <h3>Steps</h3>
    <ol class="card steps">${v.steps.map((s) => `<li style="margin-bottom:8px">${esc(s.text)}${s.warning ? `<div class="small" style="color:var(--red)"><b>Warning:</b> ${esc(s.warning)}</div>` : ""}</li>`).join("")}</ol>
    ${v.hazards.length ? `<section class="card"><div class="title">Hazards it covers</div><div class="row wrap">${v.hazards.map((h) => `<span class="chip">${esc(h.name)}</span>`).join("")}</div></section>` : ""}
    ${v.references ? `<section class="card"><div class="title">References</div><p class="small" style="white-space:pre-line">${esc(v.references)}</p></section>` : ""}
    ${v.competency_items.length ? `<section class="card"><div class="title">Competency sign-offs for this SOG</div>${v.competency_items.map((i) => `<a href="#/competency/${i.id}">${esc(i.name)}</a>`).join("<br>")}</section>` : ""}
    ${v.acknowledged_at ? `<div class="card green"><div class="title">You read this version</div><div class="small">${fmtDate(v.acknowledged_at)}</div></div>` : ""}
    ${v.can.ack ? `<section class="card"><div class="title">Acknowledge</div><p>${esc(v.statement)}</p><button class="btn big block" id="ack">I have read it</button></section>` : ""}
    ${v.can.approve ? `<section class="card"><div class="title">Publish or send back</div>
      <label class="f" for="dn">Note (needed if sending back)</label><textarea id="dn" style="min-height:64px"></textarea>
      <label class="f" for="ed">Effective from</label><input id="ed" type="date">
      <div class="row" style="margin-top:8px"><button class="btn secondary grow" id="rej">Send back</button><button class="btn grow" id="pub">Publish</button></div></section>` : ""}
    ${v.can.revise ? `<details class="card"><summary class="title">Change this SOG</summary>
      <p class="small">A published SOG is never edited. This starts a new version for approval.</p>
      <label class="check"><input type="checkbox" id="minor"><span class="t">Minor change only (typo, wording). Earlier acknowledgements carry over and sign-offs aren't flagged for a refresher.</span></label>
      <button class="btn block" id="rev" style="margin-top:8px">Start new version</button></details>` : ""}
    ${v.acks ? `<details class="card"><summary class="title">Read by ${v.acks.done.length} of ${v.acks.done.length + v.acks.missing.length}</summary>
      ${v.acks.missing.length ? `<div class="f">Not read yet</div>${v.acks.missing.map((m) => `<div>${esc(m.name)}</div>`).join("")}` : ""}
      ${v.acks.done.length ? `<div class="f">Read</div>${v.acks.done.map((m) => `<div class="row"><span class="grow">${esc(m.name)}</span><span class="muted small">${fmtDate(m.at)}</span></div>`).join("")}` : ""}</details>` : ""}
    ${v.versions.length > 1 ? `<h3>Versions</h3><div class="row wrap">${v.versions.map((x) => `<a class="btn small ${x.id === v.id ? "" : "secondary"}" href="#/sog/v/${x.id}">v${x.version} ${STATUS[x.status] ? STATUS[x.status][1] : x.status}</a>`).join("")}</div>` : ""}` }), (el) => {
    const on = (sel, fn) => { const b = el.querySelector(sel); if (b) b.onclick = fn; };
    on("#ack", async () => { try { await api(`/api/sogs/versions/${v.id}/ack`, { method: "POST" }); toast("Thanks, recorded"); go(`#/sog/v/${v.id}`); } catch (e) { toast(e.message, 5000); } });
    on("#pub", async () => {
      try { await api(`/api/sogs/versions/${v.id}/approve`, { method: "POST", body: { note: el.querySelector("#dn").value || null, effective_date: el.querySelector("#ed").value || null } });
        toast("Published"); go(`#/sog/v/${v.id}`); } catch (e) { toast(e.message, 5000); }
    });
    on("#rej", async () => { try { await api(`/api/sogs/versions/${v.id}/reject`, { method: "POST", body: { note: el.querySelector("#dn").value } }); toast("Sent back"); go("#/sogs?status=draft"); } catch (e) { toast(e.message, 5000); } });
    on("#rev", async () => {
      try { const r = await api(`/api/sogs/${v.sog_id}/revise`, { method: "POST", body: { material: !el.querySelector("#minor").checked } }); go(`#/sog/v/${r.version_id}`); }
      catch (e) { toast(e.message, 5000); }
    });
  });
}

async function editor(v) {
  const lib = await api("/api/library");
  const hzSel = new Set(v.hazard_ids);
  const ctlSel = new Set(v.control_ids);
  const draw = () => {
    const chosen = lib.hazards.filter((h) => hzSel.has(h.id));
    return chosen.map((h) => `<div class="f">${esc(h.name)}</div>${h.controls.map((c) => `<label class="check"><input type="checkbox" data-ctl="${c.id}" ${ctlSel.has(c.id) ? "checked" : ""}><span class="t">${esc(c.text)}</span></label>`).join("")}`).join("")
      || '<div class="muted small">Pick hazards above first.</div>';
  };
  mount(layout({ title: `${v.number} draft v${v.version}`, body: `
    ${v.decision_note ? `<div class="card red"><div class="title">Sent back by the approver</div><p>${esc(v.decision_note)}</p></div>` : ""}
    <label class="f" for="title">Title</label><input id="title" type="text" value="${esc(v.title)}">
    ${v.version > 1 ? `<label class="f" for="cn">What changed in this version</label><textarea id="cn" style="min-height:64px">${esc(v.change_note || "")}</textarea>
      <label class="check"><input type="checkbox" id="mat" ${v.material ? "" : "checked"}><span class="t">Minor change only (typo, wording)</span></label>` : ""}
    <label class="f" for="pu">Purpose</label><textarea id="pu">${esc(v.purpose)}</textarea>
    <label class="f" for="sc">Scope (when it applies)</label><textarea id="sc">${esc(v.scope)}</textarea>
    <label class="f" for="st">Steps, one per line. Start a line with "!" to add it as a warning to the step above.</label>
    <textarea id="st" style="min-height:180px">${esc(v.steps.map((s) => s.text + (s.warning ? "\n! " + s.warning : "")).join("\n"))}</textarea>
    <label class="f" for="pp">PPE, one per line</label><textarea id="pp" style="min-height:64px">${esc(v.ppe.join("\n"))}</textarea>
    <label class="f" for="eq">Equipment, one per line</label><textarea id="eq" style="min-height:64px">${esc(v.equipment.join("\n"))}</textarea>
    <details class="card"><summary class="title">Hazards it covers (${hzSel.size})</summary>
      ${lib.hazards.map((h) => `<label class="check"><input type="checkbox" data-hz="${h.id}" ${hzSel.has(h.id) ? "checked" : ""}><span class="t">${esc(h.name)}</span></label>`).join("")}</details>
    <details class="card"><summary class="title">Controls that say "follow this SOG"</summary><p class="small muted">In SWMS and Take 5, these controls link to this SOG once it is published.</p><div id="ctls">${draw()}</div></details>
    <label class="f" for="rf">References (standards, codes of practice)</label><textarea id="rf" style="min-height:64px">${esc(v.references)}</textarea>
    <div id="probs">${v.problems.length ? `<div class="notice">${v.problems.map(esc).join("<br>")}</div>` : ""}</div>
    <div class="row" style="margin-top:8px"><button class="btn secondary grow" id="save">Save</button><button class="btn grow" id="sub">Send for approval</button></div>
    <button class="btn ghost block" id="del" style="margin-top:8px">Discard draft</button>` }), (el) => {
    el.querySelectorAll("[data-hz]").forEach((b) => b.onchange = () => {
      const id = Number(b.dataset.hz); if (b.checked) hzSel.add(id); else hzSel.delete(id);
      el.querySelector("#ctls").innerHTML = draw(); wireCtl();
    });
    const wireCtl = () => el.querySelectorAll("[data-ctl]").forEach((b) => b.onchange = () => { const id = Number(b.dataset.ctl); if (b.checked) ctlSel.add(id); else ctlSel.delete(id); });
    wireCtl();
    const body = () => {
      const steps = [];
      for (const l of lines(el.querySelector("#st").value)) {
        if (l.startsWith("!") && steps.length) steps[steps.length - 1].warning = l.slice(1).trim();
        else steps.push({ text: l });
      }
      const hzIds = [...hzSel];
      const okCtl = new Set(lib.hazards.filter((h) => hzSel.has(h.id)).flatMap((h) => h.controls.map((c) => c.id)));
      return { title: el.querySelector("#title").value, purpose: el.querySelector("#pu").value, scope: el.querySelector("#sc").value, steps,
        ppe: lines(el.querySelector("#pp").value), equipment: lines(el.querySelector("#eq").value), hazard_ids: hzIds,
        control_ids: [...ctlSel].filter((c) => okCtl.has(c)), references: el.querySelector("#rf").value,
        change_note: el.querySelector("#cn") ? el.querySelector("#cn").value : null,
        material: el.querySelector("#mat") ? !el.querySelector("#mat").checked : null };
    };
    const save = async () => api(`/api/sogs/versions/${v.id}`, { method: "PUT", body: body() });
    el.querySelector("#save").onclick = async () => {
      try { const r = await save(); toast("Saved"); el.querySelector("#probs").innerHTML = r.problems.length ? `<div class="notice">${r.problems.map(esc).join("<br>")}</div>` : ""; }
      catch (e) { toast(e.message, 5000); }
    };
    el.querySelector("#sub").onclick = async () => {
      try { await save(); await api(`/api/sogs/versions/${v.id}/submit`, { method: "POST" }); toast("Sent for approval"); go(`#/sog/v/${v.id}`); }
      catch (e) { toast(e.message, 6000); }
    };
    let armed = false;
    el.querySelector("#del").onclick = async () => {
      if (!armed) { armed = true; return toast("Tap Discard again to delete this draft."); }
      try { await api(`/api/sogs/versions/${v.id}`, { method: "DELETE" }); go("#/sogs"); } catch (e) { toast(e.message); }
    };
  });
}
