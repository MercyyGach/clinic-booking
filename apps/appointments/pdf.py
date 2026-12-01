"""
Patient-facing appointment record PDF. Booking-level only (doctor, time,
type, status) - never clinical content. That's a conscious boundary:
SOAP-level detail stays behind clinician-authorized channels, and a
download button doesn't get to bypass that. Extending it is a product
decision (patient right-of-access) that deserves its own design.
"""
import io

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def render_appointment_pdf(appointment):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2 * cm, bottomMargin=2 * cm)
    styles = getSampleStyleSheet()
    elements = [Paragraph("Clinique - Appointment Record", styles["Title"]), Spacer(1, 0.5 * cm)]

    rows = [
        ["Patient", appointment.patient.user.get_full_name() or appointment.patient.user.username],
        ["Doctor", f"Dr. {appointment.doctor.user.get_full_name() or appointment.doctor.user.username}"],
        ["Department", appointment.doctor.department.name],
        ["Appointment type", appointment.appointment_type.name],
        ["Date & time", appointment.start_time.strftime("%A, %d %B %Y at %H:%M")],
        ["Status", appointment.get_status_display()],
    ]
    if appointment.status == "cancelled" and appointment.cancellation_reason:
        rows.append(["Cancellation reason", appointment.cancellation_reason])

    table = Table(rows, colWidths=[5 * cm, 10 * cm])
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, "#dddddd"),
    ]))
    elements += [
        table, Spacer(1, 1 * cm),
        Paragraph("This record confirms the booking details above. It does not include clinical "
                  "notes - contact the facility directly for your full clinical record.", styles["Normal"]),
    ]
    doc.build(elements)
    buf.seek(0)
    return buf
