// Licence and ticket register: my licences, the register for supervisors and admins, and admin SWMS settings.
import { api } from "../api.js";
import { go, isSuper, layout, mount, query, route, state } from "../core.js";
import { esc, fmtDate, takeAndUpload, toast } from "../ui.js";

const ST = { current: ["green", "Current"], due: ["amber", "Expiring soon"], expired: ["red", "Expired"] };
const chip = (l) => `<span class="chip ${ST[l.status][0]}">${ST[l.status][1]}${l.expires_on ? "" : " (no expiry)"}</span>`;

function licenceCard(l, { admin = false } = {}) {
  return `<div class="card"><div class="row"><div class="grow"><div class="title">${esc(l.label)}</div>
    <div class="muted small">${l.number ? "No. " + esc(l.number) + " · " : ""}${l.expires_on ? `Expires ${fmtDate(l.expires_on, false)}${l.days_left >= 0 ? ` (${l.days_left} days)` : ""}` : "No expiry date"}</div>
    ${l.verified ? "" : '<div class="small" style="color:var(--amber);font-weight:600">Not checked by an admin yet</div>'}</div>${chip(l)}</div>
    ${l.card ? `<div class="thumbs" style="margin-top:6px"><img src="${esc(l.card)}" alt="Photo of the ${esc(l.label)} card"></div>` : ""}
    <div class="row wrap" style="margin-top:6px"><a class="btn small secondary" href="#/licence-edit/${l.id}?user=${l.user_id}">Update</a>
      ${admin && !l.verified ? `<button class="btn small" data-verify="${l.id}">Mark checked</button>` : ""}
      ${admin ? `<button class="btn small ghost" data-del="${l.id}">Delete</button>` : ""}</div></div>`;
}

function wireAdmin(el, reload) {
  el.querySelectorAll("[data-verify]").forEach((b) => b.onclick = async () => { try { await api(`/api/licences/${b.dataset.verify}/verify`, { method: "POST" }); toast("Checked"); reload(); } catch (e) { toast(e.message); } });
  const armed = new Set();
  el.querySelectorAll("[data-del]").forEach((b) => b.onclick = async () => {
    if (!armed.has(b.dataset.del)) { armed.add(b.dataset.del); return toast("Tap Delete again to remove it."); }
    try { await api(`/api/licences/${b.dataset.del}`, { method: "DELETE" }); reload(); } catch (e) { toast(e.message); }
  });
}

route("/me/licences", async () => {
  const list = await api("/api/licences");
  mount(layout({ title: "My licences and tickets", body: `
    <p class="muted">Your licences are checked when you sign a SWMS. You get a reminder 60 and 30 days before one expires.</p>
    <div class="list">${list.map((l) => licenceCard(l)).join("") || '<div class="muted">Nothing on file yet.</div>'}</div>
    <a class="btn block" href="#/licence-edit/new?user=${state.me.id}">+ Add a licence or ticket</a>` }));
}, { online: true });

route("/licences", async () => {
  if (!isSuper()) return go("#/me/licences");
  const reg = await api("/api/licences/register");
  const admin = state.me.role === "admin";
  const f = query().get("f") || "all";
  const show = (p) => f === "all" || p.licences.some((l) => l.status !== "current" || !l.verified);
  mount(layout({ title: "Licence register", body: `
    <div class="row wrap"><a class="btn small ${f === "all" ? "" : "secondary"}" href="#/licences?f=all">Everyone</a><a class="btn small ${f === "attention" ? "" : "secondary"}" href="#/licences?f=attention">Needs attention</a></div>
    ${reg.filter(show).map((p) => `<h3>${esc(p.name)}</h3><div class="list">${p.licences.map((l) => licenceCard(l, { admin })).join("") || '<div class="muted small">Nothing on file.</div>'}
      ${admin ? `<a class="btn small ghost" href="#/licence-edit/new?user=${p.user_id}">+ Add for ${esc(p.name)}</a>` : ""}</div>`).join("")}` }), (el) => wireAdmin(el, () => go(`#/licences?f=${f}`)));
}, { online: true });

route("/licence-edit/(new|\\d+)", async (id) => {
  const userId = Number(query().get("user") || state.me.id);
  const kinds = await api("/api/licences/kinds");
  let l = { kind: "electrical", number: "", issued_on: "", expires_on: "", card: null };
  if (id !== "new") {
    const list = await api(`/api/licences${userId !== state.me.id ? "?user_id=" + userId : ""}`);
    l = list.find((x) => String(x.id) === id) || l;
  }
  let cardId = null;
  mount(layout({ title: id === "new" ? "Add a licence or ticket" : "Update licence", body: `
    <label class="f" for="k">Type</label><select id="k">${kinds.map((k) => `<option value="${k.key}" ${k.key === l.kind ? "selected" : ""}>${esc(k.label)}</option>`).join("")}</select>
    <label class="f" for="n">Number</label><input id="n" type="text" value="${esc(l.number || "")}">
    <label class="f" for="i">Date issued</label><input id="i" type="date" value="${esc(l.issued_on || "")}">
    <label class="f" for="e">Expiry date</label><input id="e" type="date" value="${esc(l.expires_on || "")}">
    <div class="muted small" id="noexp"></div>
    <button class="btn secondary block" id="ph" style="margin-top:8px">Photo of the card</button><div id="phok"></div>
    ${state.me.role !== "admin" ? '<div class="notice">An admin checks new or changed licences.</div>' : ""}
    <button class="btn big" id="save">Save</button>` }), (el) => {
    const hint = () => {
      const k = kinds.find((x) => x.key === el.querySelector("#k").value);
      el.querySelector("#noexp").textContent = k && !k.expires ? "This usually has no expiry date in NSW. Leave the expiry blank." : "";
    };
    el.querySelector("#k").onchange = hint; hint();
    el.querySelector("#ph").onclick = async () => {
      try { cardId = await takeAndUpload({ evidence: false }); if (cardId) el.querySelector("#phok").innerHTML = '<span class="chip green">Photo added</span>'; } catch (e) { toast(e.message); }
    };
    el.querySelector("#save").onclick = async () => {
      const body = { user_id: userId, kind: el.querySelector("#k").value, number: el.querySelector("#n").value || null,
        issued_on: el.querySelector("#i").value || null, expires_on: el.querySelector("#e").value || null, card_file_id: cardId };
      try {
        if (id === "new") await api("/api/licences", { method: "POST", body });
        else await api(`/api/licences/${id}`, { method: "PATCH", body });
        toast("Saved"); history.back();
      } catch (e) { toast(e.message, 5000); }
    };
  });
}, { online: true });

// ---------------------------------------------------------------- admin: SWMS settings
route("/admin/swms", async () => {
  if (state.me.role !== "admin") return go("#/");
  const c = await api("/api/swms-config");
  const m = c.risk_matrix;
  const leg = c.legislation;
  mount(layout({ title: "SWMS settings", body: `
    <div class="card amber"><div class="title">Placeholders</div><p>The bands, wording and dollar figures are placeholders until they are matched to the Border to Border SWMS template.</p></div>
    <h3>Risk bands (likelihood × consequence)</h3>
    <div class="row"><label class="grow">Low up to<input id="lo" type="number" value="${m.bands.low_max}"></label><label class="grow">Medium up to<input id="me" type="number" value="${m.bands.medium_max}"></label><label class="grow">High up to<input id="hi" type="number" value="${m.bands.high_max}"></label></div>
    <div class="muted small">Above the high limit is Extreme, up to 25.</div>
    <label class="f" for="mx">Highest after-controls rating allowed without a written reason</label>
    <select id="mx">${["low", "medium", "high"].map((b) => `<option ${m.max_after_without_reason === b ? "selected" : ""}>${b}</option>`).join("")}</select>
    <h3>Likelihood wording</h3>
    ${m.likelihood.map((x, i) => `<div class="card"><b>${i + 1} (${esc(x.letter)})</b><input type="text" data-ll="${i}" value="${esc(x.label)}"><input type="text" data-lt="${i}" value="${esc(x.text)}" style="margin-top:4px"></div>`).join("")}
    <h3>Consequence wording</h3>
    ${m.consequence.map((x, i) => `<div class="card"><b>${i + 1}</b><input type="text" data-cl="${i}" value="${esc(x.label)}">
      <label class="f small">People</label><input type="text" data-cp="${i}" value="${esc(x.people)}"><label class="f small">Business</label><input type="text" data-cb="${i}" value="${esc(x.business)}"></div>`).join("")}
    <h3>High-risk construction work categories</h3>
    <textarea id="cats" style="min-height:200px">${esc(c.high_risk_categories.join("\n"))}</textarea><div class="muted small">One per line. Check the wording against the WHS Regulation 2025.</div>
    <h3>References</h3>
    <label class="f" for="act">Act</label><input id="act" type="text" value="${esc(leg.act)}">
    <label class="f" for="reg">Regulation</label><input id="reg" type="text" value="${esc(leg.regulation)}">
    <label class="f" for="std">Risk standard</label><input id="std" type="text" value="${esc(leg.risk_standard)}">
    <h3>Sign-on statement</h3><textarea id="stmt">${esc(c.swms_sign_statement)}</textarea>
    <button class="btn big" id="save">Save</button>` }), (el) => {
    el.querySelector("#save").onclick = async () => {
      const q = (s) => el.querySelector(s).value;
      m.bands = { low_max: Number(q("#lo")), medium_max: Number(q("#me")), high_max: Number(q("#hi")) };
      m.max_after_without_reason = q("#mx");
      m.likelihood.forEach((x, i) => { x.label = q(`[data-ll="${i}"]`); x.text = q(`[data-lt="${i}"]`); });
      m.consequence.forEach((x, i) => { x.label = q(`[data-cl="${i}"]`); x.people = q(`[data-cp="${i}"]`); x.business = q(`[data-cb="${i}"]`); });
      try {
        await api("/api/admin/swms-settings", { method: "PUT", body: { risk_matrix: m,
          high_risk_categories: q("#cats").split("\n").map((x) => x.trim()).filter(Boolean),
          legislation: { act: q("#act"), regulation: q("#reg"), risk_standard: q("#std") }, swms_sign_statement: q("#stmt") } });
        toast("Saved");
      } catch (e) { toast(e.message, 5000); }
    };
  });
}, { online: true });
