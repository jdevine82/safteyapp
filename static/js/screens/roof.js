// Working at heights section of the SWMS builder: roof details and photos, the roof plan with markers,
// fall prevention and anchors, rescue plan and roof surface check. Also the read-only view used on jobs,
// in approval and on the guest page.
import { api } from "../api.js";
import { go, layout, mount, route } from "../core.js";
import { esc, fmtDate, takeAndUpload, toast, uuid } from "../ui.js";
import { draft, loadDraft, saveNow, saveState, scheduleSave, swmsCfg } from "./swms.js";

const MARK_COLOUR = { access: "#16803D", anchor: "#1D4ED8", skylight: "#CA8A04", nogo: "#DC2626", rescue: "#9333EA" };
const MARK_LETTER = { access: "A", anchor: "N", skylight: "S", nogo: "X", rescue: "R" };
const LINE_COLOUR = { rope: "#1D4ED8", ridge: "#EA580C" };
const SURFACE_ANS = { yes: "Yes", na: "N/A" };

// which part of the section a problem belongs to (the server's wording)
function partOf(p) {
  if (p.includes("surface check") || p.includes("N/A") || p.startsWith("rescue plan")) return "rescue";
  if (p.includes("roof plan")) return "plan";
  if (p.startsWith("answer") || p.includes("edge height") || p.includes("asbestos") || p.includes("photo of")) return "details";
  return "fall";
}
const roofProblems = (v, part) => (v.problems || []).filter((p) => p.startsWith("Working at heights"))
  .map((p) => p.replace(/^Working at heights: /, "")).filter((p) => !part || partOf(p) === part);
const problemsCard = (list, part) => `<div id="roofprob" data-part="${part || ""}">${problemsInner(list)}</div>`;
const problemsInner = (list) => list.length ? `<div class="card amber"><div class="title">Still to do (${list.length})</div><ul class="problems">${list.map((p) => `<li>${esc(p)}</li>`).join("")}</ul></div>` : '<div class="card green"><div class="title">This part is complete</div></div>';
// keep the "Still to do" list current as the draft autosaves
window.addEventListener("swms:saved", () => {
  const box = document.getElementById("roofprob");
  if (box && draft()) box.innerHTML = problemsInner(roofProblems(draft(), box.dataset.part));
});

function radios(name, options, value, sub = {}) {
  return `<div class="list">${Object.entries(options).map(([k, l]) => `<label class="check ${value === k ? "on" : ""}"><input type="radio" name="${name}" value="${k}" ${value === k ? "checked" : ""}><span><span class="t">${esc(l)}</span>${sub[k] ? `<span class="s">${esc(sub[k])}</span>` : ""}</span></label>`).join("")}</div>`;
}
function bindRadios(el, name, set, after) {
  el.querySelectorAll(`input[name="${name}"]`).forEach((r) => r.onchange = () => {
    el.querySelectorAll(`input[name="${name}"]`).forEach((x) => x.closest(".check").classList.toggle("on", x.checked));
    set(r.value); scheduleSave(); if (after) after(r.value);
  });
}
const back = (vid) => `<a class="btn big" href="#/swms/v/${vid}/roof" style="margin-top:12px">Done</a>`;

// ---------------------------------------------------------------- plan drawing (shared)
export function planSvg(plan) {
  const lines = (plan.lines || []).map((ln) => `<polyline points="${ln.pts.map((p) => `${p[0] * 1000},${p[1] * 1000}`).join(" ")}" fill="none" stroke="${LINE_COLOUR[ln.t]}" stroke-width="8" stroke-linejoin="round" vector-effect="non-scaling-stroke" style="stroke-width:4px"/>`).join("");
  let n = 0;
  const marks = (plan.markers || []).map((m) => {
    const label = MARK_LETTER[m.t] + (m.t === "anchor" ? ++n : "");
    return `<g transform="translate(${m.x * 1000},${m.y * 1000})"><ellipse rx="26" ry="26" fill="${MARK_COLOUR[m.t]}" stroke="#fff" stroke-width="4"/>
      <text text-anchor="middle" dy="10" font-size="28" font-weight="700" fill="#fff" font-family="sans-serif">${label}</text></g>`;
  }).join("");
  return `<svg class="plan-ov" viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden="true">${lines}${marks}</svg>`;
}
const planBox = (url, plan, id = "") => url ? `<div class="plan" ${id ? `id="${id}"` : ""}><img src="${esc(url)}" alt="Roof plan">${planSvg(plan)}</div>` : "";
const planKey = (labels) => `<div class="muted small">${Object.entries(labels.markers).map(([k, l]) => `<span style="color:${MARK_COLOUR[k]};font-weight:700">${MARK_LETTER[k]}</span> ${esc(l)}`).join(" · ")} · <span style="color:${LINE_COLOUR.rope};font-weight:700">—</span> rope line · <span style="color:${LINE_COLOUR.ridge};font-weight:700">—</span> ridge line</div>`;

// ---------------------------------------------------------------- read view (approval, job, guest)
export function roofReadHtml(r, L, address) {
  const d = r.details, f = r.fall, rs = r.rescue;
  const lab = (group, k) => (L[group] || {})[k] || "-";
  return `<section class="card"><div class="title">Roof</div><div class="kv" style="margin-top:6px">
      <b>Building</b><span>${esc(lab("building", d.building))}</span><b>Material</b><span>${esc(lab("material", d.material))}</span>
      <b>Pitch</b><span>${esc(lab("pitch", d.pitch))}</span><b>Edge height</b><span>${d.edge_height_m != null ? esc(d.edge_height_m) + " m" : "-"}</span>
      <b>Skylights</b><span>${esc(lab("skylights", d.skylights))}</span><b>Existing anchors or rails</b><span>${esc(lab("existing", d.existing))}</span>
      ${r.asbestos_check ? `<b>Asbestos</b><span>${esc(lab("asbestos", d.asbestos))}${d.asbestos_note ? ". " + esc(d.asbestos_note) : ""}</span>` : ""}</div>
      ${r.urls.ground.length || r.urls.access.length ? `<div class="thumbs" style="margin-top:8px">${[...r.urls.ground, ...r.urls.access].map((u) => `<img src="${esc(u)}" alt="Roof photo">`).join("")}</div>` : ""}</section>
    ${r.urls.plan ? `<section class="card"><div class="title">Roof plan</div>${planBox(r.urls.plan, r.plan)}${planKey(L)}</section>` : ""}
    <section class="card"><div class="title">Fall prevention</div><p><b>${esc(lab("fall", f.level))}</b></p>
      ${f.level && f.level !== "guardrail" ? `<div class="small"><b>Why not edge protection or scaffold:</b> ${esc(lab("lower_reasons", f.lower_reason))}${f.lower_note ? ". " + esc(f.lower_note) : ""}</div>` : ""}
      ${f.level === "arrest" ? `<div class="small"><b>Why restraint isn't practical:</b> ${esc(f.arrest_reason)}</div>` : ""}
      ${r.review ? `<div class="muted small">Reviewed by ${esc(r.review.by)}, ${fmtDate(r.review.at)}</div>` : ""}
      ${r.harness ? `<h4>Anchors</h4><ol>${r.anchors.map((a) => `<li><b>${esc(lab("anchor_types", a.type))}</b>: ${esc(a.where)} · ${a.rating_kn || 0} kN, ${a.persons} person${a.persons === 1 ? "" : "s"}${a.other_approval ? `<div class="muted small">Approved by ${esc(a.other_approval.by)}; competent person ${esc(a.other_approval.competent_person)}</div>` : ""}</li>`).join("")}</ol>
        <div class="small"><b>First anchor:</b> ${esc(r.first_anchor.method)}. <b>Installer protected by:</b> ${esc(r.first_anchor.protection)}</div>
        <div class="small"><b>Harnesses and lanyards:</b> ${esc(r.gear_detail.map((g) => g.name + (g.asset_tag ? ` (${g.asset_tag})` : "")).join(", ") || "-")}</div>` : ""}</section>
    <section class="card"><div class="title">Roof surface check</div><div class="kv" style="margin-top:6px">${Object.entries(L.surface).map(([k, l]) => `<b>${esc(l)}</b><span>${esc(SURFACE_ANS[r.surface[k]] || "-")}</span>`).join("")}</div></section>
    ${r.harness ? rescueHtml(rs, address) : ""}`;
}
export function rescueHtml(rs, address) {
  return `<section class="card red"><div class="title">Rescue plan</div>
    <p>${esc(rs.method)}</p><div class="kv"><b>Rescuer</b><span>${esc(rs.rescuer || "-")}</span><b>Rescue kit</b><span>${esc(rs.kit_location)}</span>
    <b>Target time</b><span>${esc(rs.target_minutes)} minutes</span>${address ? `<b>Site address</b><span>${esc(address)}</span>` : ""}</div>
    <h4>Call 000</h4><p style="white-space:pre-line">${esc(rs.call_000)}</p>
    <h4>Suspension trauma</h4><p>${esc(rs.suspension)}</p>
    <div class="small"><b>Nobody works alone in a harness.</b> Start the check-in timer on the job while anyone is on the roof.</div></section>`;
}

// ---------------------------------------------------------------- hub
route("/swms/v/(\\d+)/roof", async (vid) => {
  const v = await loadDraft(vid);
  if (!v.can.edit || !v.roof) return go(`#/swms/v/${vid}`);
  const part = (href, title, sub) => {
    const n = roofProblems(v, href).length;
    return `<a class="card link" href="#/swms/v/${vid}/roof/${href}"><div class="row"><div class="title grow">${title}</div>${n ? `<span class="chip amber">${n} to do</span>` : '<span class="chip green">Done</span>'}</div><div class="muted small">${sub}</div></a>`;
  };
  mount(layout({ title: "Working at heights", body: `<div class="row"><div class="grow"></div>${saveState()}</div>
    <p class="muted">This job involves a roof or a fall of more than 2 m. Work through each part. Everything here goes in the SWMS PDF.</p>
    <div class="list">
      ${part("details", "1. Roof details and photos", "Building, material, pitch, edge height, skylights, asbestos")}
      ${part("plan", "2. Roof plan", "Draw on a roof photo, a satellite screenshot or a hand-drawn plan")}
      ${part("fall", "3. Fall prevention and anchors", "Best option first, anchors and their proof, harnesses")}
      ${part("rescue", "4. Rescue plan and roof surface check", v.roof.harness ? "Needed because a harness is used" : "Roof surface check")}
    </div>
    <a class="btn big" href="#/swms/v/${vid}">Back to the SWMS</a>` }));
}, { online: true });

// ---------------------------------------------------------------- 1. details and photos
route("/swms/v/(\\d+)/roof/details", async (vid) => {
  const v = await loadDraft(vid);
  if (!v.can.edit || !v.roof) return go(`#/swms/v/${vid}`);
  const L = swmsCfg().roof, d = v.roof.details;
  const photoRow = (k, label) => `<div class="card"><div class="title">${label}</div>
    <div class="thumbs" id="th-${k}">${v.roof.photos[k].map((id, i) => v.roof.urls && v.roof.urls[k] && v.roof.urls[k][i] ? `<img src="${esc(v.roof.urls[k][i])}" alt="${label}">` : '<span class="chip green">Photo added</span>').join("")}</div>
    <div class="row" style="margin-top:6px"><button class="btn small" data-ph="${k}">Take photo</button>${v.roof.photos[k].length ? `<button class="btn small ghost" data-clr="${k}">Remove all</button>` : ""}</div></div>`;
  const draw = (top) => { const y = window.scrollY; draw0(); if (!top) window.scrollTo(0, y); };
  const draw0 = () => mount(layout({ title: "Roof details", body: `<div class="row"><div class="grow"></div>${saveState()}</div>
    <h3>Building type</h3>${radios("building", L.building, d.building)}
    <h3>Roof material</h3>${radios("material", L.material, d.material)}
    <div id="asb">${["fibro", "unknown"].includes(d.material) ? `<div class="card amber"><div class="title">Asbestos check</div><p class="small">Fibro or unknown roofs may contain asbestos. Don't walk on fibro sheeting, and don't drill or cut it.</p>
      ${radios("asbestos", L.asbestos, d.asbestos)}<label class="f" for="asn">How you'll avoid disturbing it</label><textarea id="asn" style="min-height:64px">${esc(d.asbestos_note)}</textarea></div>` : ""}</div>
    <h3>Pitch</h3>${radios("pitch", L.pitch, d.pitch)}
    <label class="f" for="eh">Edge height (metres, the highest fall)</label><input id="eh" type="number" inputmode="decimal" step="0.1" min="0" value="${d.edge_height_m ?? ""}">
    <h3>Skylights or clear sheets</h3>${radios("skylights", L.skylights, d.skylights)}
    <h3>Existing anchors or rails</h3>${radios("existing", L.existing, d.existing)}
    <label class="f" for="nt">Anything else about the roof (optional)</label><textarea id="nt" style="min-height:64px">${esc(d.notes)}</textarea>
    <h3>Photos</h3>${photoRow("ground", "The roof from the ground")}${photoRow("access", "The access point")}
    ${problemsCard(roofProblems(draft(), "details"), "details")}
    ${back(vid)}` }), (el) => {
    for (const k of ["building", "material", "pitch", "skylights", "existing", "asbestos"]) bindRadios(el, k, (val) => { d[k] = val; }, k === "material" ? async () => { await saveNow(); draw(); } : null);
    el.querySelector("#eh").addEventListener("input", (e) => { d.edge_height_m = e.target.value === "" ? null : Number(e.target.value); scheduleSave(); });
    el.querySelector("#nt").addEventListener("input", (e) => { d.notes = e.target.value; scheduleSave(); });
    const asn = el.querySelector("#asn");
    if (asn) asn.addEventListener("input", (e) => { d.asbestos_note = e.target.value; scheduleSave(); });
    el.querySelectorAll("[data-ph]").forEach((b) => b.onclick = async () => {
      try { const id = await takeAndUpload({ evidence: true }); if (!id) return; v.roof.photos[b.dataset.ph].push(id); await saveNow(); draw(); }
      catch (e) { toast(e.message, 5000); }
    });
    el.querySelectorAll("[data-clr]").forEach((b) => b.onclick = async () => { v.roof.photos[b.dataset.clr] = []; await saveNow(); draw(); });
  });
  draw(true);
}, { online: true });

// ---------------------------------------------------------------- 2. plan
route("/swms/v/(\\d+)/roof/plan", async (vid) => {
  const v = await loadDraft(vid);
  if (!v.can.edit || !v.roof) return go(`#/swms/v/${vid}`);
  const L = swmsCfg().roof, plan = v.roof.plan;
  let tool = "access", line = null;
  const tools = { ...L.markers, rope: L.lines.rope, ridge: L.lines.ridge, remove: "Remove" };
  const draw = (top) => { const y = window.scrollY; draw0(); if (!top) window.scrollTo(0, y); };
  const draw0 = () => mount(layout({ title: "Roof plan", body: `<div class="row"><div class="grow"></div>${saveState()}</div>
    <h3>What is the plan drawn on?</h3>${radios("src", L.plan_sources, plan.source, { satellite: "Take a screenshot of the address in a maps app, then pick it here", hand_drawn: "A sketch on paper is fine. Markers are optional on a hand-drawn plan." })}
    <button class="btn block" id="pick" style="margin-top:8px">${plan.file_id ? "Replace the plan image" : "Add the plan image"}</button>
    ${v.roof.urls && v.roof.urls.plan ? `<h3>Tap to add markers</h3>
      <div class="chips" id="tools">${Object.entries(tools).map(([k, l]) => `<button type="button" data-tool="${k}" aria-pressed="${tool === k}"><span style="color:${MARK_COLOUR[k] || LINE_COLOUR[k] || "inherit"};font-weight:700">${MARK_LETTER[k] || (k === "remove" ? "✕" : "—")}</span> ${esc(l)}</button>`).join("")}</div>
      <div class="muted small" id="hint">${hint()}</div>
      ${planBox(v.roof.urls.plan, plan, "planbox")}
      <div class="row" style="margin-top:6px"><button class="btn small secondary" id="endline" ${line ? "" : "hidden"}>Finish the line</button><div class="grow"></div><span class="muted small">${plan.markers.length} marker${plan.markers.length === 1 ? "" : "s"}, ${plan.lines.length} line${plan.lines.length === 1 ? "" : "s"}</span></div>
      ${planKey(L)}` : (plan.file_id ? '<div class="card green">Plan image added. It appears here once saved.</div>' : "")}
    ${problemsCard(roofProblems(draft(), "plan"), "plan")}
    ${back(vid)}` }), (el) => {
    bindRadios(el, "src", (val) => { plan.source = val; }, async () => { await saveNow(); draw(); });
    el.querySelector("#pick").onclick = async () => {
      if (!plan.source) return toast("Pick what the plan is drawn on first.");
      try {
        const id = await takeAndUpload({ evidence: false, gallery: plan.source !== "photo" });
        if (!id) return;
        plan.file_id = id; plan.markers = []; plan.lines = [];
        await saveNow(); draw();
      } catch (e) { toast(e.message, 5000); }
    };
    el.querySelectorAll("[data-tool]").forEach((b) => b.onclick = () => { tool = b.dataset.tool; line = null; draw(); });
    const box = el.querySelector("#planbox");
    if (box) box.addEventListener("click", (e) => {
      const r = box.getBoundingClientRect();
      const x = Math.round(((e.clientX - r.left) / r.width) * 10000) / 10000, y = Math.round(((e.clientY - r.top) / r.height) * 10000) / 10000;
      if (tool === "remove") {
        let best = null, bd = 0.004;
        plan.markers.forEach((m, i) => { const dd = (m.x - x) ** 2 + (m.y - y) ** 2; if (dd < bd) { bd = dd; best = ["m", i]; } });
        plan.lines.forEach((ln, i) => ln.pts.forEach((p) => { const dd = (p[0] - x) ** 2 + (p[1] - y) ** 2; if (dd < bd) { bd = dd; best = ["l", i]; } }));
        if (!best) return toast("Tap right on a marker or a line point to remove it.");
        if (best[0] === "m") plan.markers.splice(best[1], 1); else plan.lines.splice(best[1], 1);
      } else if (tool === "rope" || tool === "ridge") {
        if (!line) { line = { t: tool, pts: [] }; plan.lines.push(line); }
        line.pts.push([x, y]);
      } else {
        plan.markers.push({ t: tool, x, y, n: "" });
      }
      scheduleSave(); draw();
    });
    const end = el.querySelector("#endline");
    if (end) end.onclick = () => {
      if (line && line.pts.length < 2) plan.lines.splice(plan.lines.indexOf(line), 1);
      line = null; scheduleSave(); draw();
    };
  });
  const hint = () => tool === "remove" ? "Tap a marker or line point to remove it." : (tool === "rope" || tool === "ridge")
    ? (line ? "Keep tapping to add points, then tap Finish the line." : "Tap the start of the line, then each bend.") : `Tap the plan to place: ${tools[tool]}.`;
  draw(true);
}, { online: true });

// ---------------------------------------------------------------- 3. fall prevention, anchors, gear
let opts = null;
route("/swms/v/(\\d+)/roof/fall", async (vid) => {
  const v = await loadDraft(vid);
  if (!v.can.edit || !v.roof) return go(`#/swms/v/${vid}`);
  opts = await api("/api/swms-roof-options");
  const L = swmsCfg().roof, r = v.roof, f = r.fall;
  const harness = () => ["restraint", "arrest"].includes(f.level);
  const anchorsReg = opts.gear.filter((g) => g.kind === "anchor"), gearReg = opts.gear.filter((g) => g.kind === "harness");
  const stateChip = (st) => ["ok", "due_soon"].includes(st) ? `<span class="chip green">${st === "ok" ? "In date" : "Due soon"}</span>` : `<span class="chip red">${esc(st.replace("_", " "))}</span>`;
  const proof = (a, i) => {
    const inp = (k, label, type = "text", ph = "") => `<label class="f" for="a${i}${k}">${label}</label><input id="a${i}${k}" data-a="${i}" data-k="${k}" type="${type}" value="${esc(a[k] ?? "")}" placeholder="${esc(ph)}">`;
    let x = "";
    if (a.type === "existing") x = inp("tag", "Tag or ID on the anchor") + inp("inspected_on", "Date on the inspection tag", "date");
    if (a.type === "temporary") x = `<label class="f" for="a${i}eq">From the equipment register (optional)</label><select id="a${i}eq" data-a="${i}" data-k="equipment_id"><option value="">Not in the register</option>${anchorsReg.map((g) => `<option value="${g.id}" ${a.equipment_id === g.id ? "selected" : ""}>${esc(g.name)}${g.asset_tag ? " (" + esc(g.asset_tag) + ")" : ""} · ${esc(g.state.replace("_", " "))}</option>`).join("")}</select>`
      + inp("make_model", "Make and model") + inp("installer", "Who installs it");
    if (a.type === "ridge_line" || a.type === "sling") x = inp("structure", "Structural member it's attached to", "text", "e.g. rafter, roof beam, steel column")
      + inp("checked_by", "Competent person who checked that member")
      + (a.type === "ridge_line" ? inp("far_anchor", "What the line is tied to on the far side") : "")
      + `<label class="check ${a.not_tree ? "on" : ""}" style="margin-top:8px"><input type="checkbox" data-a="${i}" data-k="not_tree" ${a.not_tree ? "checked" : ""}><span class="t">It isn't a tree, gutter, downpipe, fence, vent pipe or antenna</span></label>`;
    if (a.type === "other") x = `<label class="f" for="a${i}od">Describe the anchor</label><textarea id="a${i}od" data-a="${i}" data-k="other_desc" style="min-height:64px">${esc(a.other_desc)}</textarea>`
      + (a.other_approval ? `<div class="card green"><div class="title">Approved by ${esc(a.other_approval.by)}</div><div class="small">Competent person: ${esc(a.other_approval.competent_person)}. ${esc(a.other_approval.reason)}</div></div>`
        : `<div class="card amber"><div class="title">Blocked until a supervisor approves it</div><label class="f" for="a${i}cp">Competent person who checked it</label><input id="a${i}cp" type="text">
          <label class="f" for="a${i}rs">Reason it's safe</label><textarea id="a${i}rs" style="min-height:56px"></textarea><button class="btn small" data-oa="${i}" style="margin-top:6px">Approve this anchor</button></div>`);
    return x;
  };
  const anchorCard = (a, i) => `<div class="card"><div class="row"><div class="title grow">Anchor ${i + 1}</div><button class="btn small ghost" data-rm="${i}">Remove</button></div>
    <label class="f" for="a${i}t">Type</label><select id="a${i}t" data-a="${i}" data-k="type" data-redraw="1"><option value="">Pick…</option>${Object.entries(L.anchor_types).map(([k, l]) => `<option value="${k}" ${a.type === k ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
    <label class="f" for="a${i}w">Where it is</label><input id="a${i}w" data-a="${i}" data-k="where" type="text" value="${esc(a.where)}" placeholder="e.g. ridge, north end">
    <div class="row"><div class="grow"><label class="f" for="a${i}kn">Rated strength on the label (kN)</label><input id="a${i}kn" data-a="${i}" data-k="rating_kn" type="number" inputmode="decimal" min="0" step="0.5" value="${a.rating_kn ?? ""}"></div>
      <div class="grow"><label class="f" for="a${i}p">People per anchor</label><input id="a${i}p" data-a="${i}" data-k="persons" type="number" min="1" max="10" value="${a.persons || 1}"></div></div>
    <div class="muted small">Minimum ${esc(opts.anchor_min_kn.restraint)} kN for restraint, ${esc(opts.anchor_min_kn.arrest)} kN for fall arrest, per person. One person per anchor unless the label says otherwise. No rating, no use.</div>
    ${proof(a, i)}<div class="muted small" style="margin-top:6px">A photo of each anchor is due on the job before roof work starts.</div></div>`;
  const draw = (top) => { const y = window.scrollY; draw0(); if (!top) window.scrollTo(0, y); };
  const draw0 = () => mount(layout({ title: "Fall prevention", body: `<div class="row"><div class="grow"></div>${saveState()}</div>
    <p class="muted">Pick the best option you can use. They're listed best first.</p>
    ${radios("lvl", L.fall, f.level, { guardrail: "Best: nobody can fall", platform: "Work from an EWP or mobile scaffold instead of the roof", restraint: "Harness on a short line that can't reach the edge", arrest: "Last resort. Needs a rescue plan and a reason restraint won't work" })}
    ${f.level && f.level !== "guardrail" ? `<div class="card amber"><div class="title">Why not edge protection or scaffold?</div>
      <select id="lr"><option value="">Pick a reason…</option>${Object.entries(L.lower_reasons).map(([k, l]) => `<option value="${k}" ${f.lower_reason === k ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
      <label class="f" for="ln">Note</label><textarea id="ln" style="min-height:64px">${esc(f.lower_note)}</textarea>
      <div class="muted small">The approver must review the roof plan for any job without edge protection, scaffold or a platform.</div></div>` : ""}
    ${f.level === "arrest" ? `<div class="card red"><div class="title">Why isn't restraint practical?</div><textarea id="ar" style="min-height:64px">${esc(f.arrest_reason)}</textarea></div>` : ""}
    ${harness() ? `<h3>Anchors</h3>${r.anchors.map(anchorCard).join("")}<button class="btn dashed block" id="adda">+ Add an anchor</button>
      <h3>First anchor</h3><label class="f" for="fm">How the first anchor is installed</label><textarea id="fm" style="min-height:64px">${esc(r.first_anchor.method)}</textarea>
      <label class="f" for="fp">How the person installing it is protected from a fall</label><textarea id="fp" style="min-height:64px">${esc(r.first_anchor.protection)}</textarea>
      <h3>Harnesses and lanyards</h3><p class="muted small">From the equipment register. Out-of-date gear can't be used.</p>
      <div class="list">${gearReg.map((g) => `<label class="check ${r.gear.includes(g.id) ? "on" : ""}"><input type="checkbox" data-gear="${g.id}" ${r.gear.includes(g.id) ? "checked" : ""}><span class="grow"><span class="t">${esc(g.name)}</span><span class="s">${esc(g.asset_tag || "")} ${esc(g.make_model || "")}</span></span>${stateChip(g.state)}</label>`).join("") || '<div class="muted">No harnesses in the equipment register yet. Add them under Registers.</div>'}</div>` : ""}
    ${problemsCard(roofProblems(draft(), "fall"), "fall")}
    ${back(vid)}` }), (el) => {
    bindRadios(el, "lvl", (val) => { f.level = val; }, async () => { if (["restraint", "arrest"].includes(f.level) && !r.anchors.length) r.anchors.push({ key: uuid(), type: "", where: "", persons: 1, rating_kn: null }); await saveNow(); draw(); });
    const t = (sel, fn) => { const x = el.querySelector(sel); if (x) x.addEventListener("input", (e) => { fn(e.target.value); scheduleSave(); }); };
    t("#ln", (x) => { f.lower_note = x; }); t("#ar", (x) => { f.arrest_reason = x; });
    t("#fm", (x) => { r.first_anchor.method = x; }); t("#fp", (x) => { r.first_anchor.protection = x; });
    const lr = el.querySelector("#lr"); if (lr) lr.onchange = () => { f.lower_reason = lr.value || null; scheduleSave(); };
    el.querySelectorAll("[data-a]").forEach((inp) => {
      const a = r.anchors[Number(inp.dataset.a)], k = inp.dataset.k;
      const set = () => {
        if (inp.type === "checkbox") { a[k] = inp.checked; inp.closest(".check").classList.toggle("on", inp.checked); }
        else if (["rating_kn", "persons", "equipment_id"].includes(k)) a[k] = inp.value === "" ? null : Number(inp.value);
        else a[k] = inp.value;
        scheduleSave();
      };
      inp.addEventListener(inp.tagName === "SELECT" || inp.type === "checkbox" ? "change" : "input", async () => { set(); if (inp.dataset.redraw) { await saveNow(); draw(); } });
    });
    el.querySelectorAll("[data-rm]").forEach((b) => b.onclick = async () => { r.anchors.splice(Number(b.dataset.rm), 1); await saveNow(); draw(); });
    const adda = el.querySelector("#adda"); if (adda) adda.onclick = async () => { r.anchors.push({ key: uuid(), type: "", where: "", persons: 1, rating_kn: null }); await saveNow(); draw(); };
    el.querySelectorAll("[data-gear]").forEach((cb) => cb.onchange = () => {
      const id = Number(cb.dataset.gear);
      r.gear = cb.checked ? [...r.gear, id] : r.gear.filter((x) => x !== id);
      cb.closest(".check").classList.toggle("on", cb.checked); scheduleSave();
    });
    el.querySelectorAll("[data-oa]").forEach((b) => b.onclick = async () => {
      const i = Number(b.dataset.oa), a = r.anchors[i];
      await saveNow();
      try {
        const nv = await api(`/api/swms/versions/${vid}/roof/anchors/${a.key}/approve`, { method: "POST", body: { competent_person: el.querySelector(`#a${i}cp`).value, reason: el.querySelector(`#a${i}rs`).value } });
        a.other_approval = nv.roof.anchors.find((x) => x.key === a.key).other_approval; draft().problems = nv.problems;
        toast("Anchor approved"); draw();
      } catch (e) { toast(e.message, 6000); }
    });
  });
  draw(true);
}, { online: true });

// ---------------------------------------------------------------- 4. rescue plan and surface check
route("/swms/v/(\\d+)/roof/rescue", async (vid) => {
  const v = await loadDraft(vid);
  if (!v.can.edit || !v.roof) return go(`#/swms/v/${vid}`);
  const L = swmsCfg().roof, r = v.roof, rs = r.rescue;
  const o = r.harness ? await api("/api/swms-roof-options") : null;
  mount(layout({ title: r.harness ? "Rescue plan" : "Roof surface check", body: `<div class="row"><div class="grow"></div>${saveState()}</div>
    ${r.harness ? `<p class="muted">Needed because a harness is used. Every worker and guest reads this before signing on.</p>
      <label class="f" for="rm">How a fallen worker would be reached and brought down</label><textarea id="rm">${esc(rs.method)}</textarea>
      <label class="f" for="rr">Rescuer</label><select id="rr"><option value="">Pick…</option>${o.rescuers.map((u) => `<option value="${u.id}" ${rs.rescuer_id === u.id ? "selected" : ""} ${u.current ? "" : "disabled"}>${esc(u.name)}${u.current ? "" : " (not signed off)"}</option>`).join("")}</select>
      <div class="muted small">Only people with a current sign-off for "${esc(o.rescuer_item)}" can be the rescuer.${o.rescuer_item_id ? ` <a href="#/competency/${o.rescuer_item_id}">See the competency item</a>` : ""} The rescuer must be on the job.</div>
      <label class="f" for="rk">Where the rescue kit is</label><input id="rk" type="text" value="${esc(rs.kit_location)}" placeholder="e.g. Ute 2 tray, red bag">
      <label class="f" for="rt">Target rescue time (minutes)</label><input id="rt" type="number" min="1" max="120" value="${rs.target_minutes ?? ""}">
      <label class="f" for="c0">Call 000 steps</label><textarea id="c0" style="min-height:110px">${esc(rs.call_000)}</textarea>
      <label class="f" for="st">Suspension trauma</label><textarea id="st" style="min-height:110px">${esc(rs.suspension)}</textarea>
      <div class="notice">Nobody works alone in a harness. The job can't start unless at least two people are on it and the rescuer is one of them.</div>` : ""}
    <h3>Roof surface check</h3>
    <div class="list">${Object.entries(L.surface).map(([k, l]) => `<div class="card"><div class="title">${esc(l)}</div><div class="row">${["yes", "na"].map((a) => `<label class="check grow ${r.surface[k] === a ? "on" : ""}"><input type="radio" name="sf-${k}" value="${a}" ${r.surface[k] === a ? "checked" : ""}><span class="t">${SURFACE_ANS[a]}</span></label>`).join("")}</div></div>`).join("")}</div>
    ${problemsCard(roofProblems(draft(), "rescue"), "rescue")}
    ${back(vid)}` }), (el) => {
    const t = (sel, k, num) => { const x = el.querySelector(sel); if (x) x.addEventListener("input", () => { rs[k] = num ? (x.value === "" ? null : Number(x.value)) : x.value; scheduleSave(); }); };
    t("#rm", "method"); t("#rk", "kit_location"); t("#rt", "target_minutes", true); t("#c0", "call_000"); t("#st", "suspension");
    const rr = el.querySelector("#rr"); if (rr) rr.onchange = () => { rs.rescuer_id = rr.value ? Number(rr.value) : null; scheduleSave(); };
    for (const k of Object.keys(L.surface)) bindRadios(el, `sf-${k}`, (val) => { r.surface[k] = val; });
  });
}, { online: true });
