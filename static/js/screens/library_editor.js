// Admin library editor: tasks, hazards, controls and which hazards go with each task.
import { api } from "../api.js";
import { go, layout, mount, route, state } from "../core.js";
import { esc, toast } from "../ui.js";

const LV = { eliminate: "Remove the hazard", substitute: "Substitute", isolate: "Isolate", engineer: "Engineering", administrative: "Procedure", ppe: "PPE" };
const EFFECT = { likelihood: "Makes it less likely", consequence: "Makes it less serious", none: "Neither" };
const adminOnly = () => { if (state.me.role !== "admin") { go("#/"); return true; } return false; };
const opts = (obj, cur) => Object.entries(obj).map(([k, v]) => `<option value="${esc(k)}" ${cur === k ? "selected" : ""}>${esc(v)}</option>`).join("");
const run = (el, sel, fn) => { const b = typeof sel === "string" ? el.querySelector(sel) : sel; if (b) b.onclick = async () => { b.disabled = true; try { await fn(); } catch (e) { toast(e.message, 5000); } finally { b.disabled = false; } }; };

route("/admin/library-editor(?:/(tasks|hazards))?", async (tab = "hazards") => {
  if (adminOnly()) return;
  const lib = await api("/api/admin/library-editor");
  const t = (k, l) => `<a class="btn small ${tab === k ? "" : "secondary"}" href="#/admin/library-editor/${k}">${l}</a>`;
  let body;
  if (tab === "tasks") {
    body = `<div class="list">${lib.task_types.map((x) => `<a class="card link" href="#/admin/library-task/${x.id}"><div class="row"><div class="grow">
        <div class="title">${esc(x.name)}</div><div class="muted small">${x.hazards.length} hazard${x.hazards.length === 1 ? "" : "s"}, ${x.hazards.filter((h) => h.required).length} required</div></div>
        ${x.high_risk ? '<span class="chip red">High-risk</span>' : ""}${x.active ? "" : '<span class="chip">Not in use</span>'}</div></a>`).join("")}</div>`;
  } else {
    const cats = [...new Set(lib.hazards.map((h) => h.category))].sort();
    body = `<input type="search" id="hq" placeholder="Search hazards and controls" autocomplete="off">
      <label class="check" style="margin-top:8px"><input type="checkbox" id="showret"><span><span class="t">Show retired items</span></span></label>
      <div id="hlist">${cats.map((c) => `<h3 data-cat="${esc(c)}">${esc(c)}</h3><div class="list" data-cat="${esc(c)}">${lib.hazards.filter((h) => h.category === c).map((h) => `
        <a class="card link" href="#/admin/library-hazard/${h.id}" data-h="${esc((h.name + " " + (h.hint || "") + " " + h.controls.map((x) => x.text).join(" ")).toLowerCase())}" data-ret="${h.status === "retired" ? 1 : 0}">
          <div class="row"><div class="grow"><div class="title">${esc(h.name)}</div><div class="muted small">${h.controls.filter((x) => x.status === "approved").length} controls</div></div>
          ${h.status === "retired" ? '<span class="chip">Retired</span>' : ""}</div></a>`).join("")}</div>`).join("")}</div>`;
  }
  mount(layout({ title: "Library editor", body: `
    <p class="muted">Changes apply to new Take 5s and SWMS straight away. Nothing is deleted: retire an item to stop it being suggested. Signed documents keep the wording they were signed with.</p>
    <div class="row wrap">${t("hazards", "Hazards and controls")}${t("tasks", "Tasks")}<div class="grow"></div>
      <a class="btn small ghost" href="#/admin/library-${tab === "tasks" ? "task" : "hazard"}/new">+ New ${tab === "tasks" ? "task" : "hazard"}</a></div>
    <div style="margin-top:10px">${body}</div>` }), (el) => {
    const q = el.querySelector("#hq"), ret = el.querySelector("#showret");
    if (!q) return;
    const filter = () => {
      const s = q.value.trim().toLowerCase();
      el.querySelectorAll("a[data-h]").forEach((a) => a.classList.toggle("hidden", (!ret.checked && a.dataset.ret === "1") || (s && !a.dataset.h.includes(s))));
      el.querySelectorAll("div.list[data-cat]").forEach((d) => {
        const any = [...d.querySelectorAll("a[data-h]")].some((a) => !a.classList.contains("hidden"));
        d.classList.toggle("hidden", !any);
        el.querySelector(`h3[data-cat="${CSS.escape(d.dataset.cat)}"]`).classList.toggle("hidden", !any);
      });
    };
    q.addEventListener("input", filter); ret.addEventListener("change", filter); filter();
  });
}, { online: true });

// ---- one hazard and its controls
route("/admin/library-hazard/(new|\\d+)", async (id) => {
  if (adminOnly()) return;
  const lib = await api("/api/admin/library-editor");
  const isNew = id === "new";
  const h = isNew ? { name: "", category: "", hint: "", status: "approved", controls: [] } : lib.hazards.find((x) => String(x.id) === id);
  if (!h) throw new Error("Hazard not found.");
  const used = lib.task_types.filter((tt) => tt.hazards.some((l) => l.hazard_id === h.id));
  const sogOpts = (cur) => `<option value="">None</option>${lib.sogs.map((s) => `<option value="${s.id}" ${cur === s.id ? "selected" : ""}>${esc(s.title)}</option>`).join("")}`;
  const ctl = (c, i, n) => `<div class="card ${c.status === "retired" ? "muted" : ""}" data-c="${c.id}">
    <div class="row"><div class="grow small muted">${c.status === "retired" ? "Retired" : `Control ${i + 1}`}</div>
      <button class="btn small ghost" data-up="${c.id}" ${i === 0 ? "disabled" : ""} aria-label="Move up">↑</button><button class="btn small ghost" data-down="${c.id}" ${i === n - 1 ? "disabled" : ""} aria-label="Move down">↓</button></div>
    <label class="f" for="ct-${c.id}">Wording</label><textarea id="ct-${c.id}" rows="2">${esc(c.text)}</textarea>
    <div class="row wrap"><div class="grow"><label class="f" for="cl-${c.id}">Type of control</label><select id="cl-${c.id}">${opts(LV, c.level)}</select></div>
      <div class="grow"><label class="f" for="ce-${c.id}">Effect on the risk</label><select id="ce-${c.id}">${opts(EFFECT, c.effect)}</select></div></div>
    <label class="f" for="cs-${c.id}">Linked SOG</label><select id="cs-${c.id}">${sogOpts(c.sog_id)}</select>
    <label class="check" style="margin-top:8px"><input type="checkbox" id="cr-${c.id}" ${c.required ? "checked" : ""}><span><span class="t">Required</span><span class="s">Always ticked when this hazard is on a Take 5</span></span></label>
    <label class="check" style="margin-top:6px"><input type="checkbox" id="cp-${c.id}" ${c.photo_required ? "checked" : ""}><span><span class="t">Photo needed</span><span class="s">Worker must photograph the control in place</span></span></label>
    <div class="row wrap" style="margin-top:8px"><button class="btn small" data-save="${c.id}">Save</button>
      <button class="btn small ghost" data-ret="${c.id}">${c.status === "retired" ? "Bring back" : "Retire"}</button></div></div>`;
  const active = h.controls.filter((c) => c.status === "approved"), retired = h.controls.filter((c) => c.status === "retired");
  mount(layout({ title: isNew ? "New hazard" : "Edit hazard", body: `
    <section class="card">
      <label class="f" for="hn">Hazard</label><input type="text" id="hn" value="${esc(h.name)}" placeholder="For example: Falls from a ladder">
      <label class="f" for="hc">Category</label><input type="text" id="hc" list="cats" value="${esc(h.category)}" placeholder="For example: heights">
      <datalist id="cats">${lib.categories.map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
      <label class="f" for="hh">Hint for workers (optional)</label><input type="text" id="hh" value="${esc(h.hint || "")}">
      <div class="row wrap" style="margin-top:10px"><button class="btn grow" id="savehz">${isNew ? "Add hazard" : "Save"}</button>
        ${isNew ? "" : `<button class="btn ghost" id="rethz">${h.status === "retired" ? "Bring back" : "Retire hazard"}</button>`}</div>
      ${!isNew && used.length ? `<p class="muted small">Linked to: ${used.map((u) => esc(u.name)).join(", ")}.</p>` : ""}
      ${h.status === "retired" ? '<p class="muted small">Retired: not suggested on new Take 5s or SWMS.</p>' : ""}</section>
    ${isNew ? "" : `<h3>Controls</h3><p class="muted small">Shown to workers grouped by type (remove the hazard first, PPE last), in this order within each type.</p>
      <div class="list">${active.map((c, i) => ctl(c, i, active.length)).join("") || '<div class="muted">No controls yet.</div>'}</div>
      <section class="card" style="margin-top:10px"><h3 style="margin-top:0">Add a control</h3>
        <textarea id="nct" rows="2" placeholder="What the worker does"></textarea>
        <div class="row wrap"><div class="grow"><label class="f" for="ncl">Type of control</label><select id="ncl">${opts(LV, "administrative")}</select></div>
          <div class="grow"><label class="f" for="nce">Effect on the risk</label><select id="nce">${opts(EFFECT, "likelihood")}</select></div></div>
        <button class="btn block" id="addc" style="margin-top:8px">Add control</button></section>
      ${retired.length ? `<details style="margin-top:10px"><summary class="muted">Retired controls (${retired.length})</summary><div class="list" style="margin-top:8px">${retired.map((c, i) => ctl(c, i, retired.length)).join("")}</div></details>` : ""}`}` }), (el) => {
    const hzBody = (status = h.status) => ({ name: el.querySelector("#hn").value, category: el.querySelector("#hc").value || "other", hint: el.querySelector("#hh").value, status });
    run(el, "#savehz", async () => {
      const r = await api(isNew ? "/api/admin/library-editor/hazards" : `/api/admin/library-editor/hazards/${h.id}`, { method: isNew ? "POST" : "PUT", body: hzBody() });
      toast("Saved");
      if (isNew) go(`#/admin/library-hazard/${r.id}`);
    });
    run(el, "#rethz", async () => {
      await api(`/api/admin/library-editor/hazards/${h.id}`, { method: "PUT", body: hzBody(h.status === "retired" ? "approved" : "retired") });
      toast(h.status === "retired" ? "Brought back" : "Retired"); go(`#/admin/library-hazard/${h.id}`);
    });
    const reload = () => go(`#/admin/library-hazard/${h.id}`);
    const cBody = (c, status = c.status) => ({ text: el.querySelector(`#ct-${c.id}`).value, level: el.querySelector(`#cl-${c.id}`).value,
      effect: el.querySelector(`#ce-${c.id}`).value, sog_id: el.querySelector(`#cs-${c.id}`).value ? Number(el.querySelector(`#cs-${c.id}`).value) : null,
      required: el.querySelector(`#cr-${c.id}`).checked, photo_required: el.querySelector(`#cp-${c.id}`).checked, status });
    for (const c of h.controls) {
      run(el, `[data-save="${c.id}"]`, async () => { await api(`/api/admin/library-editor/controls/${c.id}`, { method: "PUT", body: cBody(c) }); toast("Control saved"); });
      run(el, `[data-ret="${c.id}"]`, async () => { await api(`/api/admin/library-editor/controls/${c.id}`, { method: "PUT", body: cBody(c, c.status === "retired" ? "approved" : "retired") }); reload(); });
    }
    const move = async (cid, d) => {
      const ids = active.map((c) => c.id), i = ids.indexOf(cid), j = i + d;
      if (j < 0 || j >= ids.length) return;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      await api(`/api/admin/library-editor/hazards/${h.id}/control-order`, { method: "PUT", body: [...ids, ...retired.map((c) => c.id)] }); reload();
    };
    el.querySelectorAll("[data-up]").forEach((b) => run(el, b, () => move(Number(b.dataset.up), -1)));
    el.querySelectorAll("[data-down]").forEach((b) => run(el, b, () => move(Number(b.dataset.down), 1)));
    run(el, "#addc", async () => {
      await api(`/api/admin/library-editor/hazards/${h.id}/controls`, { method: "POST", body: { text: el.querySelector("#nct").value, level: el.querySelector("#ncl").value, effect: el.querySelector("#nce").value } });
      toast("Control added"); reload();
    });
  });
}, { online: true });

// ---- one task and its hazards
route("/admin/library-task/(new|\\d+)", async (id) => {
  if (adminOnly()) return;
  const lib = await api("/api/admin/library-editor");
  const isNew = id === "new";
  const t = isNew ? { name: "", keywords: [], high_risk: false, needs_roof_screens: false, active: true, required_licences: [], hazards: [] } : lib.task_types.find((x) => String(x.id) === id);
  if (!t) throw new Error("Task not found.");
  const link = Object.fromEntries(t.hazards.map((l) => [l.hazard_id, l]));
  const hz = lib.hazards.filter((h) => h.status === "approved");
  const linked = hz.filter((h) => link[h.id]), other = hz.filter((h) => !link[h.id]);
  const hrow = (h) => { const l = link[h.id]; return `<div class="card" data-hz="${h.id}" data-name="${esc(h.name.toLowerCase())}">
    <label class="check"><input type="checkbox" data-on="${h.id}" ${l ? "checked" : ""}><span><span class="t">${esc(h.name)}</span><span class="s">${esc(h.category)}</span></span></label>
    <div class="${l ? "" : "hidden"}" data-more="${h.id}"><label class="check" style="margin-top:6px"><input type="checkbox" data-req="${h.id}" ${l && l.required ? "checked" : ""}><span><span class="t">Required</span><span class="s">Always added to this task's Take 5</span></span></label>
      <input type="text" data-why="${h.id}" placeholder="Why it's required (shown to the worker)" value="${esc((l && l.reason) || "")}" class="${l && l.required ? "" : "hidden"}" style="margin-top:6px"></div></div>`; };
  mount(layout({ title: isNew ? "New task" : "Edit task", body: `
    <section class="card">
      <label class="f" for="tn">Task name</label><input type="text" id="tn" value="${esc(t.name)}" placeholder="For example: Split system installation">
      <label class="f" for="tk">Words workers might use (comma separated)</label><input type="text" id="tk" value="${esc(t.keywords.join(", "))}" placeholder="split, wall unit, head unit">
      <label class="check" style="margin-top:8px"><input type="checkbox" id="thr" ${t.high_risk ? "checked" : ""}><span><span class="t">High-risk construction work</span><span class="s">A SWMS is required before work starts</span></span></label>
      <label class="check" style="margin-top:6px"><input type="checkbox" id="troof" ${t.needs_roof_screens ? "checked" : ""}><span><span class="t">Roof work</span><span class="s">Adds the working-at-heights screens to the SWMS</span></span></label>
      <label class="check" style="margin-top:6px"><input type="checkbox" id="tact" ${t.active ? "checked" : ""}><span><span class="t">In use</span><span class="s">Untick to stop offering this task</span></span></label>
      ${lib.licence_kinds.length ? `<label class="f">Licences checked at SWMS sign-on</label><div class="list">${lib.licence_kinds.map((k) => `<label class="check"><input type="checkbox" data-lic="${esc(k.key)}" ${t.required_licences.includes(k.key) ? "checked" : ""}><span><span class="t">${esc(k.label)}</span></span></label>`).join("")}</div>` : ""}
      <button class="btn block" id="savet" style="margin-top:10px">${isNew ? "Add task" : "Save task"}</button></section>
    ${isNew ? "" : `<h3>Hazards for this task</h3><p class="muted small">Ticked hazards are suggested for this task. Required ones are always on its Take 5.</p>
      <div class="list">${linked.map(hrow).join("")}</div>
      <details style="margin-top:10px" ${linked.length ? "" : "open"}><summary>Add more hazards (${other.length})</summary>
        <input type="search" id="lq" placeholder="Search hazards" style="margin-top:8px" autocomplete="off"><div class="list" id="others" style="margin-top:8px">${other.map(hrow).join("")}</div></details>
      <button class="btn block" id="savel" style="margin-top:10px">Save hazards</button>`}` }), (el) => {
    run(el, "#savet", async () => {
      const body = { name: el.querySelector("#tn").value, keywords: el.querySelector("#tk").value.split(","), high_risk: el.querySelector("#thr").checked,
        needs_roof_screens: el.querySelector("#troof").checked, active: el.querySelector("#tact").checked,
        required_licences: [...el.querySelectorAll("[data-lic]")].filter((x) => x.checked).map((x) => x.dataset.lic) };
      const r = await api(isNew ? "/api/admin/library-editor/task-types" : `/api/admin/library-editor/task-types/${t.id}`, { method: isNew ? "POST" : "PUT", body });
      toast("Saved");
      if (isNew) go(`#/admin/library-task/${r.id}`);
    });
    el.querySelectorAll("[data-on]").forEach((x) => x.addEventListener("change", () => el.querySelector(`[data-more="${x.dataset.on}"]`).classList.toggle("hidden", !x.checked)));
    el.querySelectorAll("[data-req]").forEach((x) => x.addEventListener("change", () => el.querySelector(`[data-why="${x.dataset.req}"]`).classList.toggle("hidden", !x.checked)));
    const lq = el.querySelector("#lq");
    if (lq) lq.addEventListener("input", () => { const s = lq.value.trim().toLowerCase(); el.querySelectorAll("#others [data-hz]").forEach((c) => c.classList.toggle("hidden", s && !c.dataset.name.includes(s))); });
    run(el, "#savel", async () => {
      const body = [...el.querySelectorAll("[data-on]")].filter((x) => x.checked).map((x) => {
        const hid = x.dataset.on;
        return { hazard_id: Number(hid), required: el.querySelector(`[data-req="${hid}"]`).checked, reason: el.querySelector(`[data-why="${hid}"]`).value };
      });
      await api(`/api/admin/library-editor/task-types/${t.id}/hazards`, { method: "PUT", body });
      toast("Hazards saved"); go(`#/admin/library-task/${t.id}`);
    });
  });
}, { online: true });
