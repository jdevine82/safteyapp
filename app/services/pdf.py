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
                tag += " <font color='#9A6200'>(added on site, not yet checked)</font>"
            if c.photo_required:
                tag += " <font color='#384D94'>(photo " + ("to follow" if c.photo_later and not photos_by_control.get(c.id) else "attached") + ")</font>"
            ctl_lines.append("• " + esc(c.text) + tag)
        col = RISK_COLOURS.get(h.residual_risk, "#1B2240")
        data.append([Paragraph(esc(h.name) + (" <i>(added)</i>" if h.custom else ""), BODY),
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
