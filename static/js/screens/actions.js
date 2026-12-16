import { api } from "../api.js";
import { go, isSuper, layout, mount, route, state } from "../core.js";
import { esc, fmtDate, toast } from "../ui.js";

route("/actions(?:/(open|done|mine|all))?", async (filter = "open") => {
  const r = await api(`/api/actions?filter=${filter}`);
  const sup = isSuper();
  const staff = sup ? await api("/api/users/staff") : [];
  const chip = (a) => a.status === "done" ? '<span class="chip green">Done</span>' : a.overdue ? '<span class="chip red">Overdue</span>'
    : a.days_left !== null && a.days_left <= 7 ? `<span class="chip amber">Due in ${a.days_left} day${a.days_left === 1 ? "" : "s"}</span>` : '<span class="chip">Open</span>';
  const src = (a) => a.source_type === "incident" ? `From <a href="#/incident/${esc(a.source_id)}">INC-${esc(a.source_id)}</a>.` : a.source_type === "take5" ? "From a Take 5." : "";
  const tab = (f, l) => `<a class="btn small ${filter === f ? "" : "secondary"}" href="#/actions/${f}">${l}</a>`;
  mount(layout({ title: "Corrective actions", body: `
    <div class="row"><span class="chip amber">Open ${r.counts.open}</span><span class="chip red">Overdue ${r.counts.overdue}</span><span class="chip green">Done ${r.counts.done}</span></div>
    <div class="row">${tab("open", "Open")}${tab("mine", "Mine")}${tab("done", "Done")}</div>
    <div class="list">${r.items.map((a) => `<div class="card"><div class="row"><div class="title grow">${esc(a.title)}</div>${chip(a)}</div>
      <div class="muted">Owner ${esc(a.owner || "-")}. ${a.due_date ? `Due ${fmtDate(a.due_date, false)}.` : ""} ${src(a)}</div>
      ${a.done_note ? `<div class="small">Done: ${esc(a.done_note)}</div>` : ""}
      ${a.status === "open" && (a.owner_id === state.me.id || sup) ? `<details><summary class="small">Mark done</summary>
        <textarea data-note="${a.id}" placeholder="What was done?"></textarea><button class="btn small" data-done="${a.id}">Mark done</button></details>` : ""}</div>`).join("") || '<div class="muted">Nothing here.</div>'}</div>
    ${sup ? `<details class="card"><summary class="title">Add an action</summary>
      <label class="f" for="t">Action</label><input id="t" type="text">
      <label class="f" for="o">Owner</label><select id="o">${staff.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("")}</select>
      <label class="f" for="d">Due</label><input id="d" type="date">
      <button class="btn block" id="add" style="margin-top:8px">Add action</button></details>` : ""}` }), (el) => {
    el.querySelectorAll("[data-done]").forEach((b) => b.onclick = async () => {
      try { await api(`/api/actions/${b.dataset.done}`, { method: "PATCH", body: { status: "done", done_note: el.querySelector(`[data-note="${b.dataset.done}"]`).value } }); toast("Done"); go(`#/actions/${filter}`); }
      catch (e) { toast(e.message); }
    });
    const add = el.querySelector("#add");
    if (add) add.onclick = async () => {
      try { await api("/api/actions", { method: "POST", body: { title: el.querySelector("#t").value, owner_id: Number(el.querySelector("#o").value), due_date: el.querySelector("#d").value } }); toast("Added"); go("#/actions/open"); }
      catch (e) { toast(e.message); }
    };
  });
}, { online: true });
