// Competency sign-offs: items, questionnaire, supervisor practical check, register, my sign-offs.
import { api } from "../api.js";
import { go, isSuper, layout, mount, route, state } from "../core.js";
import { esc, fmtDate, signaturePad, takeAndUpload, toast } from "../ui.js";

const ST = { none: "", practical_due: "amber", needs_practice: "amber", current: "green", refresher_due: "red" };
const stChip = (st, label) => `<span class="chip ${ST[st] || ""}">${esc(label)}</span>`;
const lines = (t) => t.split("\n").map((x) => x.trim()).filter(Boolean);

route("/competency", async () => {
  const items = await api("/api/competency/items");
  const sup = isSuper();
  mount(layout({ title: "Competency sign-offs", body: `
    <p class="muted small">Training records for equipment and procedures. Results find training gaps; they are not used to rank anyone.</p>
    ${sup ? `<div class="row wrap"><a class="btn small secondary" href="#/competency/to-do">Practical checks to do</a><a class="btn small secondary" href="#/competency/register">Register</a><a class="btn small" href="#/competency-edit/new">+ Add item</a></div>` : ""}
    <div class="list">${items.map((i) => `<a class="card link" href="#/competency/${i.id}"><div class="row"><div class="grow"><div class="title">${esc(i.name)}</div>
      <div class="muted small">${i.risk === "high" ? "High risk: questions and a practical check" : "Questions"}${i.sog ? " · " + esc(i.sog.title) : ""}${i.active ? "" : " · not in use"}</div></div>
      ${stChip(i.my_state, i.my_label)}</div></a>`).join("") || '<div class="muted">No items yet.</div>'}</div>` }));
}, { online: true });

route("/me/competency", async () => {
  const rows = await api("/api/competency/mine");
  mount(layout({ title: "My sign-offs", body: list(rows, false) + '<a class="btn secondary block" href="#/competency">All items</a>' }));
}, { online: true });

function list(rows, showName) {
  return `<div class="list">${rows.map((r) => `<a class="card link" href="#/competency/signoff/${r.id}"><div class="row"><div class="grow"><div class="title">${esc(showName ? r.name + ": " + r.item : r.item)}</div>
    <div class="muted small">${r.signed_off_at ? "Signed off " + fmtDate(r.signed_off_at, false) : r.quiz_at ? "Questions passed " + fmtDate(r.quiz_at, false) : ""}${r.refresh_due ? " · refresher " + fmtDate(r.refresh_due, false) : ""}${r.refresh_flag ? " · " + esc(r.refresh_flag) : ""}</div></div>
    ${stChip(r.state, r.label)}</div></a>`).join("") || '<div class="muted">Nothing here yet.</div>'}</div>`;
}

route("/competency/to-do", async () => {
  const rows = await api("/api/competency/to-do");
  mount(layout({ title: "Practical checks", body: `<p class="muted small">Workers who passed the questions for a high-risk item and need a practical check. You can't check yourself.</p>
    <div class="list">${rows.map((r) => `<a class="card link" href="#/competency/check/${r.id}"><div class="row"><div class="grow"><div class="title">${esc(r.name)}</div><div class="muted small">${esc(r.item)} · questions ${r.quiz_score}% on try ${r.quiz_tries}</div></div>${stChip(r.state, r.label)}</div></a>`).join("") || '<div class="muted">Nothing to do.</div>'}</div>` }));
}, { online: true });

route("/competency/register", async () => {
  const r = await api("/api/competency/register");
  const short = { current: "✓", practical_due: "P", needs_practice: "!", refresher_due: "R", none: "" };
  mount(layout({ title: "Competency register", body: `
    <p class="muted small">✓ signed off · P practical check due · ! needs more practice · R refresher due · blank not signed off</p>
    <div style="overflow-x:auto"><table class="grid small"><thead><tr><th></th>${r.items.map((i) => `<th title="${esc(i.name)}">${esc(i.name)}${i.risk === "high" ? " *" : ""}</th>`).join("")}</tr></thead>
    <tbody>${r.staff.map((u) => `<tr><th><a href="#/competency/person/${u.id}">${esc(u.name)}</a></th>${r.items.map((i) => { const c = r.cells[u.id + ":" + i.id];
      return `<td class="${ST[c.state] || ""}">${c.signoff_id ? `<a href="#/competency/signoff/${c.signoff_id}">${short[c.state]}</a>` : ""}</td>`; }).join("")}</tr>`).join("")}</tbody></table></div>
    <p class="muted small">* high risk</p>` }));
}, { online: true });

route("/competency/person/(\\d+)", async (uid) => {
  const rows = await api(`/api/competency/people/${uid}`);
  mount(layout({ title: "Sign-offs", body: list(rows, true) }));
}, { online: true });

route("/competency/signoff/(\\d+)", async (id) => {
  const s = await api(`/api/competency/signoffs/${id}`);
  mount(layout({ title: s.item, body: `
    <div class="row wrap">${stChip(s.state, s.label)}<span class="chip">${s.risk === "high" ? "High risk" : "Low risk"}</span></div>
    <div class="card kv"><b>Worker</b><span>${esc(s.name)}</span><b>Questions</b><span>${s.quiz_score != null ? `${s.quiz_score}% on try ${s.quiz_tries}, ${fmtDate(s.quiz_at)}` : "-"}</span>
      ${s.supervisor ? `<b>Checked by</b><span>${esc(s.supervisor)}</span>` : ""}${s.signed_off_at ? `<b>Signed off</b><span>${fmtDate(s.signed_off_at)}</span>` : ""}
      ${s.refresh_due ? `<b>Refresher due</b><span>${fmtDate(s.refresh_due, false)}</span>` : ""}${s.sog_version ? `<b>SOG version</b><span>${s.sog_version}</span>` : ""}
      ${s.refresh_flag ? `<b>Refresher needed</b><span>${esc(s.refresh_flag)}</span>` : ""}</div>
    ${s.checks.length ? `<div class="card"><div class="title">Practical check</div>${s.checks.map((c) => `<div class="row"><span class="grow">${esc(c.point)}</span><span class="small">${c.told ? "Told" : "-"} / ${c.showed ? "Showed" : "-"}</span></div>`).join("")}
      ${s.note ? `<p class="small" style="white-space:pre-line">${esc(s.note)}</p>` : ""}${s.photo ? `<div class="thumbs"><img src="${esc(s.photo)}" alt="Set-up photo"></div>` : ""}</div>` : ""}
    ${s.signatures.length ? `<div class="card"><div class="small">"${esc(s.statement)}"</div><div class="row wrap">${s.signatures.map((g) => `<div><img src="${esc(g.png)}" alt="Signature" style="height:60px;background:#fff"><div class="small">${esc(g.name)}${g.note ? " (" + esc(g.note) + ")" : ""}</div></div>`).join("")}</div></div>` : ""}
    ${isSuper() && ["practical_due", "needs_practice"].includes(s.status) && s.user_id !== state.me.id ? `<a class="btn block" href="#/competency/check/${s.id}">Do the practical check</a>` : ""}
    <a class="btn secondary block" href="#/competency/${s.item_id}">Open the item</a>` }));
}, { online: true });

// ---------------------------------------------------------------- item and questionnaire
route("/competency/(\\d+)", async (id) => {
  const it = await api(`/api/competency/items/${id}`);
  const sup = isSuper();
  const canTake = it.questions_ready && it.active && !["practical_due"].includes(it.my_state);
  mount(layout({ title: it.name, body: `
    <div class="row wrap">${stChip(it.my_state, it.my_label)}<span class="chip">${it.risk === "high" ? "High risk" : "Low risk"}</span><span class="chip">Pass mark ${it.pass_mark}%</span></div>
    ${it.my_signoff && it.my_signoff.refresh_flag ? `<div class="card amber"><div class="title">Refresher needed</div><p>${esc(it.my_signoff.refresh_flag)}</p></div>` : ""}
    ${it.sog ? `<a class="card link" href="#/sog/${it.sog.id}"><div class="title">Read the SOG first</div><div class="muted small">${esc(it.sog.number)} ${esc(it.sog.title)}</div></a>` : ""}
    ${it.video_url ? `<a class="btn secondary block" href="${esc(it.video_url)}" target="_blank" rel="noopener">Watch the training video</a>` : ""}
    ${it.key_points.length ? `<div class="card"><div class="title">Key points</div><ul>${it.key_points.map((k) => `<li>${esc(k)}</li>`).join("")}</ul></div>` : ""}
    ${it.risk === "high" ? '<p class="small muted">After the questions, a supervisor checks you on the job and you both sign.</p>' : '<p class="small muted">Passing the questions is the sign-off.</p>'}
    ${!it.questions_ready ? '<div class="notice">The questions haven\'t been approved yet.</div>' : ""}
    ${it.my_state === "practical_due" ? '<div class="notice">Questions passed. Ask a supervisor for the practical check.</div>' : ""}
    ${canTake ? `<div id="quiz"><button class="btn big block" id="start">${it.my_state === "current" ? "Do the questions again" : "Start the questions"}</button></div>` : ""}
    ${it.attempts.length ? `<details class="card"><summary class="title">My tries</summary>${it.attempts.map((a) => `<div class="row"><span class="grow">${fmtDate(a.at)}</span><span class="chip ${a.passed ? "green" : "amber"}">${a.score}%</span></div>`).join("")}</details>` : ""}
    ${sup ? `<div class="row wrap"><a class="btn small secondary" href="#/competency-edit/${it.id}">Edit item</a>
      ${it.question_count && !it.questions_ready ? '<button class="btn small" id="apq">Approve the questions</button>' : ""}
      ${it.questions_approved_by ? `<span class="muted small">Questions approved by ${esc(it.questions_approved_by)}</span>` : ""}</div>` : ""}` }), (el) => {
    const apq = el.querySelector("#apq");
    if (apq) apq.onclick = async () => { try { await api(`/api/competency/items/${id}/approve-questions`, { method: "POST" }); go(`#/competency/${id}`); } catch (e) { toast(e.message); } };
    const st = el.querySelector("#start");
    if (st) st.onclick = () => quiz(el.querySelector("#quiz"), it);
  });
}, { online: true });

function quiz(box, it, last = null) {
  box.innerHTML = it.questions.map((q, i) => {
    const r = last && last.results[i];
    return `<section class="card ${r ? (r.correct ? "green" : "red") : ""}"><div class="title">${i + 1}. ${esc(q.q)}</div>
      ${q.photo ? `<div class="thumbs"><img src="${esc(q.photo)}" alt=""></div>` : ""}
      ${q.options.map((o, j) => `<label class="check"><input type="radio" name="q${i}" value="${j}"><span class="t">${esc(o)}</span></label>`).join("")}
      ${r && !r.correct ? `<div class="small"><b>Right answer:</b> ${esc(q.options[r.answer])}${r.why ? `. ${esc(r.why)}` : ""}</div>` : ""}</section>`;
  }).join("") + `${last ? `<div class="notice">You got ${last.score}%. You need ${last.pass_mark}%. Read the answers above and try again.</div>` : ""}
    <button class="btn big block" id="send">Check my answers</button>`;
  box.querySelector("#send").onclick = async () => {
    const answers = it.questions.map((q, i) => { const c = box.querySelector(`input[name=q${i}]:checked`); return c ? Number(c.value) : -1; });
    if (answers.includes(-1)) return toast("Answer every question.");
    try {
      const r = await api(`/api/competency/items/${it.id}/attempt`, { method: "POST", body: { answers } });
      if (!r.passed) { quiz(box, it, r); box.scrollIntoView(); return; }
      toast(it.risk === "high" ? "Passed. Ask a supervisor for the practical check." : "Passed. You're signed off.", 5000);
      go(`#/competency/${it.id}`);
    } catch (e) { toast(e.message, 5000); }
  };
}

// ---------------------------------------------------------------- practical check
route("/competency/check/(\\d+)", async (id) => {
  const s = await api(`/api/competency/signoffs/${id}`);
  mount(layout({ title: `Practical: ${s.item}`, body: `
    <div class="card kv"><b>Worker</b><span>${esc(s.name)}</span><b>Questions</b><span>${s.quiz_score}% on try ${s.quiz_tries}</span></div>
    <h3>Key points</h3><p class="small muted">Tick Told when you explained it, and Showed when they did it in front of you.</p>
    ${s.key_points.map((k, i) => `<div class="card"><div class="title">${esc(k)}</div><div class="row">
      <label class="check grow"><input type="checkbox" data-t="${i}"><span class="t">Told</span></label><label class="check grow"><input type="checkbox" data-s="${i}"><span class="t">Showed</span></label></div></div>`).join("")}
    <button class="btn secondary block" id="ph">Photo of the set-up (optional)</button><div id="phok"></div>
    <div class="f">Result</div><div class="seg"><button type="button" class="low" data-res="competent" aria-pressed="false">Competent</button><button type="button" class="high" data-res="needs_practice" aria-pressed="false">Needs more practice</button></div>
    <label class="f" for="nt">Note</label><textarea id="nt" style="min-height:64px"></textarea>
    <div id="sigs"><p>"${esc(s.statement)}"</p>
      <div class="f">${esc(s.name)} signs</div><canvas class="sigpad" id="pw" aria-label="Worker signs here"></canvas><button class="btn small ghost" id="cw">Clear</button>
      <div class="f">${esc(state.me.name)} (supervisor) signs</div><canvas class="sigpad" id="ps" aria-label="Supervisor signs here"></canvas><button class="btn small ghost" id="cs">Clear</button></div>
    <button class="btn big block" id="save" style="margin-top:8px">Save</button>` }), (el) => {
    const pw = signaturePad(el.querySelector("#pw")), ps = signaturePad(el.querySelector("#ps"));
    el.querySelector("#cw").onclick = () => pw.clear();
    el.querySelector("#cs").onclick = () => ps.clear();
    let result = null, photo = null;
    el.querySelectorAll("[data-res]").forEach((b) => b.onclick = () => { result = b.dataset.res; el.querySelectorAll("[data-res]").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); });
    el.querySelector("#ph").onclick = async () => { try { photo = await takeAndUpload({ evidence: true }); if (photo) el.querySelector("#phok").innerHTML = '<span class="chip green">Photo added</span>'; } catch (e) { toast(e.message); } };
    el.querySelector("#save").onclick = async () => {
      if (!result) return toast("Choose Competent or Needs more practice.");
      if (result === "competent" && (pw.isEmpty() || ps.isEmpty())) return toast("You both need to sign.");
      const checks = s.key_points.map((k, i) => ({ point: k, told: el.querySelector(`[data-t="${i}"]`).checked, showed: el.querySelector(`[data-s="${i}"]`).checked }));
      try {
        const r = await api(`/api/competency/signoffs/${id}/practical`, { method: "POST", body: { checks, result, note: el.querySelector("#nt").value || null, photo_id: photo,
          worker_png: pw.isEmpty() ? null : pw.toDataURL(), supervisor_png: ps.isEmpty() ? null : ps.toDataURL() } });
        toast(r.state === "current" ? "Signed off" : "Saved: more practice needed", 4000); go(`#/competency/signoff/${id}`);
      } catch (e) { toast(e.message, 6000); }
    };
  });
}, { online: true });

// ---------------------------------------------------------------- add or edit an item
route("/competency-edit/(new|\\d+)", async (id) => {
  const [it, sogs] = await Promise.all([id === "new" ? null : api(`/api/competency/items/${id}`), api("/api/sogs")]);
  const admin = state.me.role === "admin";
  const v = it || { name: "", sog: null, risk: "low", key_points: [], video_url: "", questions: [], pass_mark_custom: null, refresher_months: 24, active: true };
  let qs = v.questions.map((q) => ({ ...q }));
  const qHtml = () => qs.map((q, i) => `<section class="card"><div class="row"><div class="title grow">Question ${i + 1}</div><button class="btn small ghost" data-delq="${i}">Remove</button></div>
    <label class="f">Question</label><input type="text" data-qq="${i}" value="${esc(q.q)}">
    <label class="f">Answers, one per line</label><textarea data-qo="${i}" style="min-height:80px">${esc(q.options.join("\n"))}</textarea>
    <label class="f">Number of the right answer</label><input type="number" min="1" data-qa="${i}" value="${q.answer + 1}">
    <label class="f">Why (shown when they get it wrong)</label><input type="text" data-qw="${i}" value="${esc(q.why || "")}"></section>`).join("");
  mount(layout({ title: it ? "Edit item" : "Add item", body: `
    <label class="f" for="nm">Equipment or procedure</label><input id="nm" type="text" value="${esc(v.name)}">
    <label class="f" for="sg">SOG</label><select id="sg"><option value="">None</option>${sogs.map((s) => `<option value="${s.id}" ${v.sog && v.sog.id === s.id ? "selected" : ""}>${esc(s.title)}</option>`).join("")}</select>
    <label class="f" for="rk">Risk level${admin ? "" : " (admin sets this)"}</label><select id="rk" ${admin ? "" : "disabled"}><option value="low" ${v.risk === "low" ? "selected" : ""}>Low: questions are the sign-off</option><option value="high" ${v.risk === "high" ? "selected" : ""}>High: questions and a practical check</option></select>
    <label class="f" for="kp">Key points, one per line (the practical check ticks each one)</label><textarea id="kp">${esc(v.key_points.join("\n"))}</textarea>
    <label class="f" for="vu">Training video link (SharePoint)</label><input id="vu" type="url" value="${esc(v.video_url || "")}" placeholder="https://">
    <label class="f" for="rm">Refresher every (months)</label><input id="rm" type="number" value="${v.refresher_months}">
    ${admin ? `<label class="f" for="pm">Pass mark for this item (blank for the usual)</label><input id="pm" type="number" min="1" max="100" value="${v.pass_mark_custom ?? ""}">` : ""}
    <label class="check"><input type="checkbox" id="ac" ${v.active ? "checked" : ""}><span class="t">In use</span></label>
    <h3>Questions</h3><p class="small muted">About five. Changing them means they must be approved again before workers can take them.</p>
    <div id="qs">${qHtml()}</div><button class="btn secondary block" id="addq">+ Add question</button>
    <button class="btn big block" id="save" style="margin-top:8px">Save</button>` }), (el) => {
    const read = () => { qs = qs.map((q, i) => ({ q: el.querySelector(`[data-qq="${i}"]`).value, options: lines(el.querySelector(`[data-qo="${i}"]`).value),
      answer: Number(el.querySelector(`[data-qa="${i}"]`).value) - 1, why: el.querySelector(`[data-qw="${i}"]`).value, photo_id: q.photo_id || null })); };
    const wire = () => el.querySelectorAll("[data-delq]").forEach((b) => b.onclick = () => { read(); qs.splice(Number(b.dataset.delq), 1); el.querySelector("#qs").innerHTML = qHtml(); wire(); });
    wire();
    el.querySelector("#addq").onclick = () => { read(); qs.push({ q: "", options: [], answer: 0, why: "" }); el.querySelector("#qs").innerHTML = qHtml(); wire(); };
    el.querySelector("#save").onclick = async () => {
      read();
      const pm = el.querySelector("#pm");
      const body = { name: el.querySelector("#nm").value, sog_id: el.querySelector("#sg").value ? Number(el.querySelector("#sg").value) : null,
        risk: el.querySelector("#rk").value, key_points: lines(el.querySelector("#kp").value), video_url: el.querySelector("#vu").value || null,
        refresher_months: Number(el.querySelector("#rm").value) || 24, pass_mark: pm ? (pm.value ? Number(pm.value) : null) : v.pass_mark_custom,
        active: el.querySelector("#ac").checked, questions: qs };
      try {
        const r = await api(it ? `/api/competency/items/${id}` : "/api/competency/items", { method: it ? "PUT" : "POST", body });
        toast("Saved"); go(`#/competency/${r.id}`);
      } catch (e) { toast(e.message, 6000); }
    };
  });
}, { online: true });
