"""PDF reports for a doctor: one patient's full history, or a report on all of their patients."""
from io import BytesIO
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .engine import TZ
from .records import _has_allergy

INK, SOFT, BLUE, LILAC, SAGE = colors.HexColor("#1c2a52"), colors.HexColor("#56648a"), colors.HexColor("#3d6fd8"), colors.HexColor("#efeafb"), colors.HexColor("#e6f3ea")
KIND = {"first": "First visit", "follow_up": "Follow-up"}
STATUS = {"completed": "Completed", "no_show": "No-show", "booked": "Booked", "checked_in": "Checked in", "in_session": "In session"}


def _styles():
    s = getSampleStyleSheet()
    base = dict(fontName="Helvetica", textColor=INK, leading=13, fontSize=9.5)
    return {"body": ParagraphStyle("b", parent=s["Normal"], **base),
            "small": ParagraphStyle("s", parent=s["Normal"], **{**base, "fontSize": 8, "textColor": SOFT, "leading": 10}),
            "h1": ParagraphStyle("h1", parent=s["Normal"], fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=INK, spaceAfter=4),
            "h2": ParagraphStyle("h2", parent=s["Normal"], fontName="Helvetica-Bold", fontSize=12, leading=16, textColor=BLUE, spaceBefore=10, spaceAfter=4),
            "h3": ParagraphStyle("h3", parent=s["Normal"], fontName="Helvetica-Bold", fontSize=10, leading=13, textColor=INK, spaceBefore=6),
            "label": ParagraphStyle("l", parent=s["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=SOFT, spaceBefore=5),
            "cell": ParagraphStyle("c", parent=s["Normal"], **{**base, "fontSize": 8, "leading": 10})}


def _p(text, style):
    return Paragraph(escape("" if text is None else str(text)).replace("\n", "<br/>"), style)


def _d(iso):
    return iso[:10] if iso else "-"


def _pretty(iso):
    if not iso:
        return "-"
    from datetime import date
    return date.fromisoformat(iso[:10]).strftime("%d %b %Y")


def _meds_text(meds):
    return "; ".join(" ".join(x for x in (m.get("name"), m.get("dose"), f"({m['how']})" if m.get("how") else "") if x) for m in meds) or "-"


def _table(rows, widths, st, header=True):
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#dfe6f3")),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), LILAC)]
    t.setStyle(TableStyle(style))
    return t


def _patient_section(prof, st, full=True):
    p, s = prof["patient"], prof["stats"]
    out = [_p(p["name"], st["h1"]), HRFlowable(width="100%", thickness=0.6, color=BLUE, spaceAfter=6)]
    info = [[_p("Phone", st["label"]), _p(p["phone"], st["body"]), _p("Email", st["label"]), _p(p["email"] or "-", st["body"])],
            [_p("Status", st["label"]), _p({"active": "Active", "left": "Left the practice", "deceased": "Deceased"}.get(p["status"], p["status"]), st["body"]),
             _p("Consent recorded", st["label"]), _p(_pretty(p["consent_at"]), st["body"])],
            [_p("Visits completed", st["label"]), _p(s["visits"], st["body"]), _p("No-shows", st["label"]), _p(s["no_shows"], st["body"])],
            [_p("First seen", st["label"]), _p(_pretty(s["first_seen"]), st["body"]), _p("Last visit", st["label"]), _p(_pretty(s["last_visit"]), st["body"])],
            [_p("Next visit", st["label"]), _p(_pretty(s["next_visit"]) + (" " + s["next_visit"][11:16] if s["next_visit"] else ""), st["body"]), "", ""]]
    t = Table(info, colWidths=[30 * mm, 55 * mm, 32 * mm, 55 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    out += [t, Spacer(1, 4)]
    if _has_allergy(p["allergies"]):
        box = Table([[_p("Allergies: " + p["allergies"], st["body"])]], colWidths=[172 * mm])
        box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LILAC), ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor("#6a52c4")),
                                 ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        out += [box, Spacer(1, 4)]
    else:
        out.append(_p("Allergies: " + (p["allergies"] or "none recorded"), st["small"]))
    out += [Paragraph("Current medicines", st["h2"]), _p(_meds_text(prof["current_meds"]), st["body"])]
    if not full:
        last = next((v for v in prof["history"] if v["status"] == "completed"), None)
        plan = next((f["value"] for f in last["fields"] if f["key"] == "plan"), "") if last else ""
        out += [Paragraph("Latest plan", st["h2"]), _p(plan or "No signed visits yet.", st["body"])]
        return out
    out.append(Paragraph("Visit history", st["h2"]))
    if not prof["history"]:
        out.append(_p("No completed visits yet.", st["body"]))
    for v in prof["history"]:
        block = [_p(f"{_pretty(v['date'])} · {KIND[v['kind']]} · {STATUS.get(v['status'], v['status'])}", st["h3"])]
        for f in v["fields"]:
            block += [_p(f["label"], st["label"]), _p(f["value"], st["body"])]
        if v["meds"]:
            block += [_p("Medicines", st["label"]), _p(_meds_text(v["meds"]), st["body"])]
        if v["followup"] or v["weeks"]:
            block += [_p("Follow-up", st["label"]), _p((f"In {v['weeks']} weeks. " if v["weeks"] else "") + v["followup"], st["body"])]
        for a in v["addenda"]:
            block += [_p(f"Addendum · {_d(a['at'])} {a['at'][11:16]}", st["label"]), _p(a["text"], st["body"])]
        block.append(HRFlowable(width="100%", thickness=0.3, color=colors.HexColor("#dfe6f3"), spaceBefore=6))
        out.append(KeepTogether(block[:4]))
        out += block[4:]
    return out


def build(doctor, profiles, scope, detail, now=None):
    """scope: 'one' or 'all'; detail: 'full' or 'summary'. Returns the PDF as bytes."""
    now = (now or timezone.now()).astimezone(TZ)
    st = _styles()
    clinic = doctor.clinic.name
    title = "Patient history report" if scope == "one" else "Patient report: all patients"

    def page(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 9)
        canvas.setFillColor(BLUE)
        canvas.drawString(18 * mm, A4[1] - 12 * mm, "Clinique")
        canvas.setFillColor(SOFT)
        canvas.setFont("Helvetica", 9)
        canvas.drawString(18 * mm + 42, A4[1] - 12 * mm, f"-  {clinic}")
        canvas.drawRightString(A4[0] - 18 * mm, A4[1] - 12 * mm, "CONFIDENTIAL - patient health information")
        canvas.setFont("Helvetica", 8)
        canvas.drawString(18 * mm, 10 * mm, f"Prepared for {doctor.name} on {now.strftime('%d %b %Y, %H:%M')}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=20 * mm, bottomMargin=18 * mm,
                            title=f"{title} - {clinic}", author=doctor.name, subject="Clinique patient report")
    story = []
    if scope == "all":
        story += [_p(title, st["h1"]), _p(f"{clinic} · {doctor.name} · {len(profiles)} patient{'s' if len(profiles) != 1 else ''}", st["small"]), Spacer(1, 8)]
        rows = [[_p(h, st["label"]) for h in ("Patient", "Phone", "Status", "Visits", "Last visit", "Next visit", "Allergies", "Current medicines")]]
        for pr in profiles:
            p, s = pr["patient"], pr["stats"]
            rows.append([_p(p["name"], st["cell"]), _p(p["phone"], st["cell"]), _p(p["status"].capitalize(), st["cell"]), _p(s["visits"], st["cell"]),
                         _p(_pretty(s["last_visit"]), st["cell"]), _p(_pretty(s["next_visit"]), st["cell"]),
                         _p(p["allergies"] if _has_allergy(p["allergies"]) else "-", st["cell"]), _p(_meds_text(pr["current_meds"]), st["cell"])])
        story.append(_table(rows, [28 * mm, 26 * mm, 14 * mm, 12 * mm, 22 * mm, 22 * mm, 21 * mm, 29 * mm], st))
        for pr in profiles:
            story += [PageBreak()] if detail == "full" else [Spacer(1, 14)]
            story += _patient_section(pr, st, full=(detail == "full"))
        if not profiles:
            story.append(_p("No patients yet.", st["body"]))
    else:
        story += _patient_section(profiles[0], st, full=True)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()
