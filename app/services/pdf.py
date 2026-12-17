"""Server-made PDFs on Border to Border letterhead (reportlab)."""
import io
from datetime import datetime
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from .storage import path_for

BLUE = colors.HexColor("#384D94")
LIGHT = colors.HexColor("#ACC8E5")
NAVY = colors.HexColor("#1B2240")
GREY = colors.HexColor("#F3F5FA")
SYD = ZoneInfo("Australia/Sydney")

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=_ss["Heading1"], textColor=NAVY, fontSize=16, spaceAfter=4)
H2 = ParagraphStyle("h2", parent=_ss["Heading2"], textColor=BLUE, fontSize=12, spaceBefore=8, spaceAfter=4)
BODY = ParagraphStyle("b", parent=_ss["BodyText"], fontSize=9.5, leading=12, textColor=NAVY)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=8, leading=10, textColor=colors.HexColor("#4A5070"))


def fmt_dt(dt: datetime | None) -> str:
    """Unambiguous dates (spec: toolbox template, '8/12/26' can be read two ways)."""
    if not dt:
        return "-"
    return dt.astimezone(SYD).strftime("%-d %b %Y, %-I:%M %p")


def esc(s) -> str:
    return (str(s or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _header(letterhead: dict, logo_path):
    def draw(canvas, doc):
        w, h = A4
        canvas.saveState()
        canvas.setFillColor(BLUE)
        canvas.rect(0, h - 28 * mm, w, 28 * mm, fill=1, stroke=0)
        x = 15 * mm
        if logo_path:
            try:
                canvas.drawImage(str(logo_path), x, h - 24 * mm, height=20 * mm, width=45 * mm,
                                 preserveAspectRatio=True, mask="auto", anchor="w")
                x += 50 * mm
            except Exception:  # noqa: BLE001 - a bad logo must not stop the PDF
                pass
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 14)
        canvas.drawString(x, h - 12 * mm, letterhead.get("business_name") or "Border to Border")
        canvas.setFont("Helvetica-Oblique", 9)
        canvas.setFillColor(LIGHT)
        canvas.drawString(x, h - 17 * mm, letterhead.get("tagline") or "")
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica", 8)
        bits = [letterhead.get("address"), letterhead.get("phone") and f"Ph {letterhead['phone']}",
                letterhead.get("abn") and f"ABN {letterhead['abn']}",
                letterhead.get("licence_numbers") and f"Lic {letterhead['licence_numbers']}"]
        canvas.drawString(x, h - 22.5 * mm, "  ·  ".join(b for b in bits if b))
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#4A5070"))
        canvas.drawString(15 * mm, 10 * mm, f"Page {doc.page}")
        canvas.drawRightString(w - 15 * mm, 10 * mm, "Generated " + fmt_dt(datetime.now(SYD)))
        canvas.restoreState()
    return draw


def _doc(buf):
    return SimpleDocTemplate(buf, pagesize=A4, topMargin=34 * mm, bottomMargin=16 * mm,
                             leftMargin=15 * mm, rightMargin=15 * mm)


def _kv_table(rows):
    t = Table([[Paragraph(f"<b>{esc(k)}</b>", BODY), Paragraph(esc(v), BODY)] for k, v in rows],
              colWidths=[45 * mm, 135 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, GREY]),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def _img(file, max_w, max_h):
    try:
        img = Image(str(path_for(file)))
        ratio = min(max_w / img.imageWidth, max_h / img.imageHeight)
        img.drawWidth, img.drawHeight = img.imageWidth * ratio, img.imageHeight * ratio
        return img
    except Exception:  # noqa: BLE001
        return Paragraph("(image missing)", SMALL)


RISK_COLOURS = {"low": "#1E7B3A", "medium": "#9A6200", "high": "#B3261E"}


def take5_pdf(t5, signatures, photos_by_control, area_photos, logo_file) -> bytes:
    """t5: Take5 with hazards loaded. signatures: list of (Signature, StoredFile)."""
    buf = io.BytesIO()
    doc = _doc(buf)
    lh = t5.letterhead or {}
    story = [Paragraph(f"Take 5 safety check  ·  T5-{t5.number or '-'}", H1)]
    job = t5.job
    rows = [
        ("Job", f"{job.title} ({job.job_number})" if job and job.job_number else (job.title if job else "No ServiceM8 job")),
        ("Location", (job.address if job else None) or t5.location_text or "-"),
        ("Task", (t5.task_type.name if t5.task_type else "") + (f": {t5.task_text}" if t5.task_text else "")),
        ("Completed by", t5.user.name + (" (apprentice)" if t5.user.is_apprentice else "")),
        ("Signed on phone", fmt_dt(t5.signed_at)),
        ("Received by server", fmt_dt(t5.received_at) + ("  (completed offline)" if t5.completed_offline else "")),
        ("GPS", f"{t5.lat:.5f}, {t5.lng:.5f}" + (f" (±{t5.gps_accuracy_m:.0f} m)" if t5.gps_accuracy_m else "")
         if t5.lat is not None else "Not recorded"),
        ("What is different today", t5.what_is_different or "-"),
        ("SWMS or permit applies", {"yes": "Yes", "no": "No", "unsure": "Not sure"}.get(t5.swms_or_permit_applies or "", "-")),
    ]
    story.append(_kv_table(rows))

    story.append(Paragraph("Hazards and controls", H2))
    data = [[Paragraph("<b>Hazard</b>", BODY), Paragraph("<b>Controls</b>", BODY), Paragraph("<b>Risk after</b>", BODY)]]
    for h in t5.hazards:
        ctl_lines = []
        for c in h.controls:
            tag = f" <font color='#4A5070'>[{c.level}]</font>"
            if c.custom:
                tag += (" <font color='#9A6200'>(AI suggestion accepted on site, not yet checked)</font>" if c.source == "ai"
                        else " <font color='#9A6200'>(added on site, not yet checked)</font>")
            elif c.source == "ai":
                tag += " <font color='#4A5070'>(suggested by AI)</font>"
            if c.photo_required:
                tag += " <font color='#384D94'>(photo " + ("to follow" if c.photo_later and not photos_by_control.get(c.id) else "attached") + ")</font>"
            ctl_lines.append("• " + esc(c.text) + tag)
        col = RISK_COLOURS.get(h.residual_risk, "#1B2240")
        hz_tag = (" <i>(AI suggestion, added)</i>" if h.custom and h.source == "ai" else " <i>(added)</i>" if h.custom
                  else " <i>(suggested by AI)</i>" if h.source == "ai" else "")
        data.append([Paragraph(esc(h.name) + hz_tag, BODY),
                     Paragraph("<br/>".join(ctl_lines) or "-", BODY),
                     Paragraph(f"<font color='{col}'><b>{h.residual_risk.title()}</b></font>", BODY)])
    t = Table(data, colWidths=[50 * mm, 105 * mm, 25 * mm], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9D2E8"))]))
    story.append(t)

    col = RISK_COLOURS.get(t5.residual_risk, "#1B2240")
    decision = "Safe to proceed" if t5.decision == "proceed" else "STOP: supervisor called"
    story.append(Paragraph("Decision", H2))
    dec_rows = [("Is it safe to proceed?", decision),
                ("Overall residual risk", t5.residual_risk.title())]
    if t5.supervisor_ack_at:
        dec_rows.append(("Supervisor acknowledged", f"{fmt_dt(t5.supervisor_ack_at)}. {t5.supervisor_ack_note or ''}"))
    story.append(_kv_table(dec_rows))

    pics = list(area_photos) + [p for ps in photos_by_control.values() for p in ps]
    if pics:
        story.append(Paragraph("Photos", H2))
        cells = [_img(f, 55 * mm, 42 * mm) for f in pics[:9]]
        grid = [cells[i:i + 3] for i in range(0, len(cells), 3)]
        story.append(Table(grid, colWidths=[60 * mm] * 3))

    story.append(Paragraph("Sign-on", H2))
    sig_rows = []
    for s, f in signatures:
        sig_rows.append([Paragraph(f"<b>{esc(s.name)}</b><br/>{esc(s.note or '')}<br/>{fmt_dt(s.signed_at)}"
                                   + (f"<br/>GPS {s.lat:.5f}, {s.lng:.5f}" if s.lat is not None else ""), BODY),
                         _img(f, 60 * mm, 20 * mm)])
    if sig_rows:
        st = Table(sig_rows, colWidths=[90 * mm, 90 * mm])
        st.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#C9D2E8"))]))
        story.append(KeepTogether(st))
    if t5.needs_cosign and not t5.cosigned_at:
        story.append(Paragraph("<font color='#9A6200'>Apprentice Take 5: supervisor co-sign still needed.</font>", BODY))
    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph("Suggestions shown in the app are aids only. The people who signed are responsible "
                           "for checking the site.", SMALL))
    doc.build(story, onFirstPage=_header(lh, path_for(logo_file) if logo_file else None),
              onLaterPages=_header(lh, path_for(logo_file) if logo_file else None))
    return buf.getvalue()


def incident_pdf(inc, letterhead, logo_file, photos, actions) -> bytes:
    buf = io.BytesIO()
    doc = _doc(buf)
    kinds = {"near_miss": "Near miss", "injury": "Injury", "damage": "Property damage", "hazard": "Hazard"}
    story = [Paragraph(f"{kinds.get(inc.kind, inc.kind)} report  ·  INC-{inc.id}", H1)]
    rows = [("Job", f"{inc.job.title}, {inc.job.address}" if inc.job else "No job"),
            ("When", fmt_dt(inc.occurred_at)), ("Reported by", inc.reporter.name),
            ("What happened", inc.description), ("People involved", inc.people_involved or "-"),
            ("Notifiable answer", {"yes": "Yes", "unsure": "Not sure", "no": "No"}[inc.notifiable]),
            ("Stop work", "Yes" if inc.stop_work else "No"), ("Status", inc.status.title())]
    if inc.safework_called_at:
        rows.append(("SafeWork NSW called", f"{inc.safework_called_by}, {fmt_dt(inc.safework_called_at)}, ref {inc.safework_reference or '-'}"))
    if inc.cause:
        rows.append(("Cause", inc.cause))
    if inc.witnesses:
        rows.append(("Witnesses", inc.witnesses))
    if inc.what_changed:
        rows.append(("What changed", inc.what_changed))
    story.append(_kv_table(rows))
    if photos:
        story.append(Paragraph("Photos", H2))
        cells = [_img(f, 55 * mm, 42 * mm) for f in photos[:9]]
        story.append(Table([cells[i:i + 3] for i in range(0, len(cells), 3)], colWidths=[60 * mm] * 3))
    if actions:
        story.append(Paragraph("Corrective actions", H2))
        story.append(_kv_table([(a.title, f"Owner {a.owner.name if a.owner else '-'}, due "
                                          f"{a.due_date.strftime('%-d %b %Y') if a.due_date else '-'}, {a.status}")
                                for a in actions]))
    doc.build(story, onFirstPage=_header(letterhead, path_for(logo_file) if logo_file else None),
              onLaterPages=_header(letterhead, path_for(logo_file) if logo_file else None))
    return buf.getvalue()


def sample_pdf(letterhead, logo_file) -> bytes:
    buf = io.BytesIO()
    doc = _doc(buf)
    story = [Paragraph("Letterhead preview", H1),
             Paragraph("This is how the header will look on new Take 5, incident and SWMS PDFs.", BODY)]
    doc.build(story, onFirstPage=_header(letterhead, path_for(logo_file) if logo_file else None))
    return buf.getvalue()


BAND_COLOURS = {"low": "#1E7B3A", "medium": "#9A6200", "high": "#B3261E", "extreme": "#7A0F0A"}
LEVEL_NAMES = {"eliminate": "Eliminate", "substitute": "Substitute", "isolate": "Isolate", "engineer": "Engineering",
               "administrative": "Administrative", "ppe": "PPE"}
TIMING = {"before_start": "photo before the job starts", "before_step": "photo before this step",
          "during": "photo during the job"}


def _band_cell(b: str, s: int, letter: str | None = None) -> Paragraph:
    col = BAND_COLOURS.get(b, "#1B2240")
    return Paragraph(f"<font color='{col}'><b>{b.title()}</b></font><br/><font size='7'>{s}{(' · ' + letter) if letter else ''}</font>", BODY)


def swms_pdf(sw, v, ctx) -> bytes:
    """ctx: matrix, legislation, statement, ratings {hazard.id: rating}, signons [(SwmsSignOn, StoredFile)],
    job, history [SwmsVersion], approver, logo, factors [(key,label)], deliveries [SwmsDelivery], evidence."""
    buf = io.BytesIO()
    doc = _doc(buf)
    lh = v.letterhead or ctx.get("letterhead") or {}
    m = ctx["matrix"]
    lk = {i + 1: x for i, x in enumerate(m["likelihood"])}
    status = {"approved": "", "superseded": "  (SUPERSEDED)", "draft": "  (DRAFT, NOT APPROVED)",
              "submitted": "  (AWAITING APPROVAL)"}.get(v.status, "")
    story = [Paragraph(f"Safe Work Method Statement  ·  {esc(sw.number)} v{v.version}{status}", H1),
             Paragraph(esc(sw.title), H2)]
    job = ctx.get("job")
    rows = [("Business", f"{lh.get('business_name') or ''}" + (f", ABN {lh['abn']}" if lh.get("abn") else "")),
            ("Address and phone", " ".join(x for x in [lh.get("address"), lh.get("phone")] if x) or "-"),
            ("Project or site", v.site or (job.address if job else "-")),
            ("Principal contractor", v.principal_contractor or "-"),
            ("Job task", v.job_task or "-")]
    if job:
        rows.append(("ServiceM8 job", f"{job.title}" + (f" (#{job.job_number})" if job.job_number else "")))
    rows += [("SWMS number and version", f"{sw.number}, version {v.version}"),
             ("Prepared by", f"{v.author.name}, {fmt_dt(v.submitted_at or v.created_at)}"),
             ("Approved by", f"{ctx['approver'].name}, {fmt_dt(v.approved_at)}" if ctx.get("approver") else "Not approved yet"),
             ("Review date", sw.review_due.strftime("%-d %b %Y") if sw.review_due else "-")]
    story.append(_kv_table(rows))

    story.append(Paragraph("High-risk construction work", H2))
    story.append(Paragraph("<br/>".join("☑ " + esc(c) for c in v.high_risk_categories) or "None identified", BODY))
    cl = v.checklists or {}
    names = {"licences": "Licences and competencies", "sds": "Safety data sheets", "plant": "Plant and equipment",
             "training": "Training", "permits": "Permits", "ppe": "PPE"}
    story.append(Paragraph("Licences, SDS, plant, training, permits and PPE", H2))
    story.append(_kv_table([(names[k], ", ".join(cl.get(k) or []) or "None") for k in names]))

    story.append(Paragraph("Site-specific factors", H2))
    sf = v.site_factors or {}
    story.append(_kv_table([(label, sf.get(key) or "-") for key, label in ctx["factors"]]))

    story.append(Paragraph("Job steps, hazards and controls", H2))
    head = ["Job step", "Hazard", "Risk before", "Controls (type) and how they are implemented", "Risk after", "Responsible"]
    data = [[Paragraph(f"<b>{h}</b>", SMALL) for h in head]]
    ev = ctx.get("evidence") or {}
    for i, s in enumerate(v.steps, 1):
        first = True
        for h in s.hazards:
            r = ctx["ratings"][h.id]
            lines = []
            for c in h.controls:
                t = f"• {esc(c.text)} <font color='#4A5070'>[{LEVEL_NAMES.get(c.level, c.level)}]</font>"
                if c.implement:
                    t += f"<br/>&nbsp;&nbsp;<i>{esc(c.implement)}</i>"
                if c.custom:
                    t += " <font color='#9A6200'>(not from the library)</font>"
                if c.photo_required:
                    got = ev.get(c.key)
                    t += f" <font color='#384D94'>({TIMING.get(c.photo_timing, 'photo')}{': ' + got if got else ''})</font>"
                lines.append(t)
            lines.append(f"<font color='#4A5070'><b>Monitored and reviewed:</b> {esc(h.monitor)}</font>")
            if h.after_reason:
                lines.append(f"<font color='#9A6200'><b>Reason for rating:</b> {esc(h.after_reason)}</font>")
            step_txt = f"<b>{i}. {esc(s.activity)}</b>" + ("<br/><font color='#B3261E'>High-risk work</font>" if s.high_risk else "")
            data.append([Paragraph(step_txt if first else "", SMALL), Paragraph(esc(h.name), SMALL),
                         _band_cell(r["before"], r["before_score"], f"{lk[h.likelihood_before]['letter']}{h.consequence_before}"),
                         Paragraph("<br/>".join(lines), SMALL),
                         _band_cell(r["after"], r["after_score"], f"{lk[h.likelihood_after]['letter']}{h.consequence_after}"),
                         Paragraph(esc(h.responsible), SMALL)])
            first = False
        if not s.hazards:
            data.append([Paragraph(f"<b>{i}. {esc(s.activity)}</b>", SMALL), "", "", "", "", ""])
    t = Table(data, colWidths=[28 * mm, 27 * mm, 16 * mm, 70 * mm, 16 * mm, 23 * mm], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9D2E8")),
                           ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
    story.append(t)

    if ctx.get("roof"):
        story += roof_story(ctx["roof"], ctx.get("evidence") or {})

    # matrix legend
    story.append(Paragraph("Risk matrix", H2))
    b = m["bands"]
    story.append(Paragraph(
        f"Rating = likelihood × consequence (1 to 25). Low 1 to {b['low_max']}, Medium {b['low_max'] + 1} to {b['medium_max']}, "
        f"High {b['medium_max'] + 1} to {b['high_max']}, Extreme {b['high_max'] + 1} to 25. Likelihood: "
        + ", ".join(f"{x['letter']} {x['label']}" for x in reversed(m["likelihood"]))
        + ". Consequence: " + ", ".join(f"{i} {x['label']}" for i, x in enumerate(m["consequence"], 1)) + ".", SMALL))

    if v.consulted:
        story.append(Paragraph("Consultation", H2))
        story.append(_kv_table([(c["name"], " ".join(x for x in [c.get("when"), c.get("comment")] if x) or "Consulted")
                                for c in v.consulted]))

    hist = ctx.get("history") or []
    if len(hist) > 1 or v.revision_reason:
        story.append(Paragraph("Revision history", H2))
        hd = [[Paragraph(f"<b>{x}</b>", SMALL) for x in ("Version", "Date", "Reason", "Changed by", "Approved by")]]
        for h in hist:
            hd.append([Paragraph(str(h["version"]), SMALL), Paragraph(h["date"], SMALL), Paragraph(esc(h["reason"]), SMALL),
                       Paragraph(esc(h["author"]), SMALL), Paragraph(esc(h["approver"]), SMALL)])
        ht = Table(hd, colWidths=[18 * mm, 32 * mm, 70 * mm, 30 * mm, 30 * mm])
        ht.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9D2E8"))]))
        story.append(ht)

    leg = ctx["legislation"]
    story.append(Paragraph("References", H2))
    story.append(Paragraph(esc(f"{leg.get('act')}; {leg.get('regulation')}; {leg.get('risk_standard')}."), SMALL))

    story.append(Paragraph("Sign-on", H2))
    story.append(Paragraph(esc(ctx["statement"]), BODY))
    sig_rows = []
    for so, f in ctx.get("signons") or []:
        who = f"<b>{esc(so.name)}</b>" + (f", {esc(so.company)}" if so.company else "") + (" (guest)" if so.guest_link_id else "")
        extra = ""
        if so.licence_number:
            extra += f"<br/>Licence {esc(so.licence_number)}"
        if so.licence_warnings:
            extra += "<br/><font color='#B3261E'>" + esc("; ".join(so.licence_warnings)) + "</font>"
        if so.cert_file_id:
            extra += ("<br/>Working at heights certificate " +
                      (f"checked {fmt_dt(so.cert_checked_at)}" if so.cert_checked_at else "<font color='#B3261E'>not checked yet</font>"))
        sig_rows.append([Paragraph(f"{who}<br/>{fmt_dt(so.signed_at)}{extra}", BODY), _img(f, 60 * mm, 18 * mm)])
    if sig_rows:
        st = Table(sig_rows, colWidths=[100 * mm, 80 * mm])
        st.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#C9D2E8"))]))
        story.append(st)
    elif job:
        story.append(Paragraph("Nobody has signed this version for this job yet.", SMALL))
    else:
        story.append(Paragraph("Sign-ons are recorded per job in the app. Download the PDF from a job to include them.", SMALL))
    dels = ctx.get("deliveries") or []
    if dels:
        story.append(Paragraph("Copies given to the principal contractor", H2))
        story.append(_kv_table([(d.recipient, f"{d.method}, {fmt_dt(d.at)}") for d in dels]))
    logo = ctx.get("logo")
    doc.build(story, onFirstPage=_header(lh, path_for(logo) if logo else None),
              onLaterPages=_header(lh, path_for(logo) if logo else None))
    return buf.getvalue()


def roof_story(ctx: dict, evidence: dict) -> list:
    """Working at heights section of the SWMS PDF: roof details, plan, fall controls, anchors, rescue plan."""
    r, lab = ctx["r"], ctx["labels"]
    d, f, rs = r["details"], r["fall"], r["rescue"]
    out = [Paragraph("Working at heights", H2)]
    rows = [("Building", lab["building"].get(d["building"] or "", "-")),
            ("Roof material", lab["material"].get(d["material"] or "", "-")),
            ("Pitch", lab["pitch"].get(d["pitch"] or "", "-")),
            ("Edge height", f"{d['edge_height_m']:g} m" if d["edge_height_m"] is not None else "-"),
            ("Skylights or clear sheets", lab["skylights"].get(d["skylights"] or "", "-")),
            ("Existing anchors or rails", lab["existing"].get(d["existing"] or "", "-"))]
    if r["asbestos_check"]:
        rows.append(("Asbestos check", lab["asbestos"].get(d["asbestos"] or "", "Not answered")
                     + (f". {d['asbestos_note']}" if d["asbestos_note"] else "")))
    if d["notes"]:
        rows.append(("Notes", d["notes"]))
    out.append(_kv_table(rows))
    photos = ctx["ground"] + ctx["access"]
    if photos:
        out.append(Paragraph("Roof from the ground and the access point", SMALL))
        out.append(_photo_grid(photos))
    if ctx.get("plan_img"):
        img = Image(io.BytesIO(ctx["plan_img"]))
        ratio = min(180 * mm / img.imageWidth, 120 * mm / img.imageHeight)
        img.drawWidth, img.drawHeight = img.imageWidth * ratio, img.imageHeight * ratio
        out.append(KeepTogether([Paragraph(f"Roof plan ({esc(lab['plan_sources'].get(r['plan']['source'] or '', 'plan'))})", BODY), img]))
        out.append(Paragraph("Key: A access point, N anchor point (numbered), S skylight or clear sheet, X no-go zone, "
                             "R rescue point. Blue line: rope line. Orange line: ridge line to the far-side anchor.", SMALL))
    frows = [("Fall prevention", lab["fall"].get(f["level"] or "", "Not chosen"))]
    if f["level"] and f["level"] != "guardrail":
        frows.append(("Why not edge protection or scaffold", lab["lower_reasons"].get(f["lower_reason"] or "", "-")
                      + (f". {f['lower_note']}" if f["lower_note"] else "")))
    if f["level"] == "arrest":
        frows.append(("Why restraint isn't practical", f["arrest_reason"] or "-"))
    if r.get("review"):
        frows.append(("Roof plan reviewed by", f"{r['review']['by']} (approver)"))
    out.append(_kv_table(frows))
    if r["harness"]:
        ad = [[Paragraph(f"<b>{x}</b>", SMALL) for x in ("#", "Anchor", "Rating", "Proof", "Photo")]]
        for i, a in enumerate(r["anchors"], 1):
            proof = []
            for k, label in (("tag", "Tag"), ("inspected_on", "Inspected"), ("make_model", "Make/model"),
                             ("installer", "Installed by"), ("structure", "Structure"), ("checked_by", "Checked by"),
                             ("far_anchor", "Far side"), ("other_desc", "Description")):
                if a.get(k):
                    proof.append(f"{label}: {esc(a[k])}")
            if a.get("other_approval"):
                oa = a["other_approval"]
                proof.append(f"Approved by {esc(oa['by'])}, competent person {esc(oa['competent_person'])}: {esc(oa['reason'])}")
            ad.append([Paragraph(str(i), SMALL),
                       Paragraph(f"{esc(lab['anchor_types'].get(a['type'] or '', '-'))}<br/>{esc(a['where'])}", SMALL),
                       Paragraph(f"{a['rating_kn'] or 0:g} kN, {a['persons']} person{'s' if a['persons'] != 1 else ''}", SMALL),
                       Paragraph("<br/>".join(proof) or "-", SMALL),
                       Paragraph(esc(evidence.get(ctx["evidence_key"](a["key"]), "Due before roof work starts")), SMALL)])
        at = Table(ad, colWidths=[8 * mm, 45 * mm, 25 * mm, 72 * mm, 30 * mm], repeatRows=1)
        at.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9D2E8"))]))
        out.append(Paragraph("Anchors", BODY))
        out.append(at)
        fa = r["first_anchor"]
        gear = ", ".join(f"{g['name']}" + (f" ({g['asset_tag']})" if g.get("asset_tag") else "") for g in r["gear_detail"])
        out.append(_kv_table([("First anchor installed by", fa["method"] or "-"),
                              ("Installer protected by", fa["protection"] or "-"),
                              ("Harnesses and lanyards", gear or "-")]))
    out.append(Paragraph("Roof surface check", BODY))
    out.append(_kv_table([(label, {"yes": "Yes", "na": "N/A"}.get(r["surface"].get(k) or "", "Not answered"))
                          for k, label in lab["surface"].items()]))
    if r["harness"]:
        out.append(Paragraph("Rescue plan", H2))
        out.append(_kv_table([("How we reach and bring down a fallen worker", rs["method"] or "-"),
                              ("Rescuer", rs["rescuer"] or "-"),
                              ("Rescue kit is", rs["kit_location"] or "-"),
                              ("Target time", f"{rs['target_minutes']} minutes" if rs["target_minutes"] else "-"),
                              ("Call 000", rs["call_000"]),
                              ("Suspension trauma", rs["suspension"]),
                              ("Rules", "Nobody works alone in a harness. The check-in timer runs while anyone is on the roof.")]))
    return out


# ---------------------------------------------------------------- phase 2d: forms, job pack, dashboard
def _photo_grid(files):
    cells = [_img(f, 55 * mm, 42 * mm) for f in files[:9]]
    while len(cells) % 3:
        cells.append("")
    return Table([cells[i:i + 3] for i in range(0, len(cells), 3)], colWidths=[60 * mm] * 3)


def _sig_table(sigs):
    rows = []
    for s, f in sigs:
        rows.append([Paragraph(f"<b>{esc(s.name)}</b>" + (f" ({esc(s.note)})" if s.note else "") + f"<br/>{fmt_dt(s.signed_at)}", BODY),
                     _img(f, 50 * mm, 18 * mm) if f else ""])
    t = Table(rows, colWidths=[90 * mm, 90 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, GREY])]))
    return t


YESNO = {"yes": "Yes", "no": "NO", "na": "N/A"}


def form_story(d, fields, files, sigs):
    story = [Paragraph(f"{esc(d['name'])}  ·  F-{d['number']}", H1)]
    rows = [("Form", f"{d['kind_label']}, version {d['version']}"), ("Filled in by", d["user"]),
            ("When", fmt_dt(datetime.fromisoformat(d["created_at"]))),
            ("Job", f"{d['job']['title']}, {d['job']['address']}" if d["job"] else "No job")]
    if d.get("equipment"):
        rows.append(("Equipment", d["equipment"]["name"] + (f" ({d['equipment']['asset_tag']})" if d["equipment"].get("asset_tag") else "")))
    p = d.get("permit")
    if p:
        rows.append(("Permit status", p["state"].title()))
        if p["issued_at"]:
            rows.append(("Issued", f"{p['issued_by']}, {fmt_dt(datetime.fromisoformat(p['issued_at']))}, valid to "
                                   f"{fmt_dt(datetime.fromisoformat(p['valid_to']))}" + (f". {p['issue_note']}" if p["issue_note"] else "")))
        if p["closed_at"]:
            rows.append(("Closed", f"{p['closed_by']}, {fmt_dt(datetime.fromisoformat(p['closed_at']))}. {p['close_note'] or ''}"))
    if d["flagged"]:
        rows.append(("Problems reported", "; ".join(d["flagged"])))
    story.append(_kv_table(rows))
    by_key = {f["label"]: f for f in fields}
    ans = []
    for r in d["answers"]:
        if r["type"] == "heading":
            if ans:
                story.append(_kv_table(ans))
                ans = []
            story.append(Paragraph(esc(r["label"]), H2))
            continue
        v = r["value"]
        if r["type"] == "yesno":
            v = YESNO.get(v, v) + (f". {r.get('note')}" if r.get("note") else "")
        elif r["type"] == "tick":
            v = "Ticked" if v else "Not ticked"
        elif r["type"] == "hazard_rating":
            v = f"Likelihood {v['l']}, consequence {v['c']}: {v['band'].title()}"
        elif r["type"] == "attendees":
            v = ", ".join(v) or "-"
        elif r["type"] == "actions":
            v = "; ".join(f"{a['title']} (owner {a.get('owner') or '-'}, due {a.get('due_date') or '-'})" for a in v) or "-"
        elif r["type"] == "photo":
            v = f"{len(v)} photo(s) below"
        elif isinstance(v, float) and v.is_integer():
            v = int(v)
        ans.append((r["label"], str(v)))
        f = by_key.get(r["label"])
        if f and files.get(f["key"]):
            story.append(_kv_table(ans))
            ans = []
            story.append(_photo_grid(files[f["key"]]))
    if ans:
        story.append(_kv_table(ans))
    if sigs:
        story.append(Paragraph("Signatures", H2))
        story.append(_sig_table(sigs))
    return story


def form_pdf(d, fields, files, sigs, letterhead, logo_file) -> bytes:
    buf = io.BytesIO()
    doc = _doc(buf)
    hdr = _header(letterhead, path_for(logo_file) if logo_file else None)
    doc.build(form_story(d, fields, files, sigs), onFirstPage=hdr, onLaterPages=hdr)
    return buf.getvalue()


def cover_pdf(title: str, rows: list[tuple[str, str]], contents: list[tuple[str, str]], letterhead, logo_file) -> bytes:
    """Job pack cover page and contents."""
    buf = io.BytesIO()
    doc = _doc(buf)
    story = [Paragraph(esc(title), H1), _kv_table(rows), Paragraph("Contents", H2)]
    story.append(_kv_table(contents) if contents else Paragraph("No safety records on this job yet.", BODY))
    hdr = _header(letterhead, path_for(logo_file) if logo_file else None)
    doc.build(story, onFirstPage=hdr, onLaterPages=hdr)
    return buf.getvalue()


def table_pdf(title: str, sections: list[tuple[str, list[tuple[str, str]]]], letterhead, logo_file, note: str = "") -> bytes:
    """Simple sectioned report (dashboard PDF)."""
    buf = io.BytesIO()
    doc = _doc(buf)
    story = [Paragraph(esc(title), H1)]
    if note:
        story.append(Paragraph(esc(note), SMALL))
    for h, rows in sections:
        story.append(Paragraph(esc(h), H2))
        story.append(_kv_table(rows) if rows else Paragraph("Nothing to show.", BODY))
    hdr = _header(letterhead, path_for(logo_file) if logo_file else None)
    doc.build(story, onFirstPage=hdr, onLaterPages=hdr)
    return buf.getvalue()
