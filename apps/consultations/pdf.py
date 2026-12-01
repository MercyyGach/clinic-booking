"""
Doctor-facing consultation PDF - full clinical content, generated only
for a doctor the view has already authorized via
doctor_can_view_consultation().
"""
import io
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def render_consultation_pdf(consultation):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2 * cm, bottomMargin=2 * cm)
    styles = getSampleStyleSheet()
    appointment = consultation.appointment

    elements = [
        Paragraph("Clinique - Consultation Record", styles["Title"]),
        Paragraph("CONFIDENTIAL - clinical record", styles["Italic"]),
        Spacer(1, 0.5 * cm),
    ]
    header = Table([
        ["Patient", appointment.patient.user.get_full_name() or appointment.patient.user.username],
        ["Doctor", f"Dr. {appointment.doctor.user.get_full_name() or appointment.doctor.user.username}"],
        ["Date", consultation.started_at.strftime("%A, %d %B %Y at %H:%M")],
        ["Type", "Follow-up" if consultation.is_follow_up else "First visit"],
    ], colWidths=[4 * cm, 11 * cm])
    header.setStyle(TableStyle([("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    elements += [header, Spacer(1, 0.7 * cm)]

    def section(title, text):
        # Escaped: clinical free-text can contain < or & which reportlab's
        # Paragraph would otherwise try to parse as markup.
        elements.append(Paragraph(title, styles["Heading3"]))
        elements.append(Paragraph(escape(text) if text else "—", styles["Normal"]))
        elements.append(Spacer(1, 0.4 * cm))

    if consultation.is_follow_up and hasattr(consultation, "follow_up_note"):
        n = consultation.follow_up_note
        section("Reason for follow-up", n.reason_for_follow_up)
        section("Progress since previous visit", n.progress_since_previous)
        section("Current symptoms", n.current_symptoms)
        section("Updated observations", n.updated_observations)
        section("Medication changes", n.medication_changes)
    elif hasattr(consultation, "first_visit_intake"):
        i = consultation.first_visit_intake
        section("Presenting complaint", i.presenting_complaint)
        section("Medical history", i.medical_history)
        section("Current medications", i.current_medications)
        section("Allergies", i.allergies)
        section("Assessment", i.assessment)
        section("Treatment plan", i.treatment_plan)

    section("Recommendations", consultation.recommendations)

    meds = list(consultation.medications.all())
    if meds:
        elements.append(Paragraph("Medications recorded", styles["Heading3"]))
        rows = [["Medication", "Dosage", "Frequency", "Start date"]]
        rows += [[m.name, m.dosage, m.frequency, str(m.start_date)] for m in meds]
        t = Table(rows, colWidths=[5 * cm, 3 * cm, 4 * cm, 3 * cm])
        t.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("GRID", (0, 0), (-1, -1), 0.5, "#dddddd"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        elements.append(t)

    doc.build(elements)
    buf.seek(0)
    return buf
