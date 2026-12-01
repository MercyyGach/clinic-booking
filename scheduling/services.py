"""All booking and clinical logic. Every function is scoped to the caller's clinic and, for doctors,
to their own patients only. Views never touch models directly for clinical data."""
import json
from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import audit
from .engine import CANCEL_HOURS, TZ, VISIT_MINUTES, Hours, can_cancel, day_grid, doctor_status
from django.db.models import Q

from .models import ACTIVE_STATUSES, Addendum, Appointment, Doctor, Patient, PatientEvent, SessionRecord, SlotOffer

FIELD_KEYS = {"complaint", "hpi", "pmh", "allergies", "curmeds", "family", "exam", "plan", "changes", "adherence", "effects"}
DISCHARGE_REASONS = {"left": "Left the practice", "deceased": "Deceased"}
HOLDS_TIME = ACTIVE_STATUSES + ("completed",)


class BookingError(Exception):
    pass


class NotFound(BookingError):
    pass


class Invalid(BookingError):
    pass


def _t(v):
    return time.fromisoformat(v) if isinstance(v, str) else v


def hours_for(clinic):
    return Hours(open=_t(clinic.opens), close=_t(clinic.closes), lunch_start=_t(clinic.lunch_starts), lunch_end=_t(clinic.lunch_ends))


def _iso(dt):
    return dt.astimezone(TZ).isoformat() if dt else None


def _day_bounds(day):
    start = datetime.combine(day, time.min, tzinfo=TZ)
    return start, start + timedelta(days=1)


def _clip(value, limit=2000):
    return str(value or "")[:limit]


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise NotFound("We couldn't find that.")


# ======================= patient side =======================
def visit_kind(patient):
    """The system, not the patient, decides: first visit until one visit has been completed."""
    return "follow_up" if Appointment.objects.filter(patient=patient, status="completed").exists() else "first"


def busy(doctor, day, now=None):
    """Booked times, plus freed times that are being held while the doctor and the next patient in line decide."""
    now = now or timezone.now()
    lo, hi = _day_bounds(day)
    rows = Appointment.objects.filter(doctor=doctor, status__in=HOLDS_TIME, starts_at__lt=hi, ends_at__gt=lo)
    held = SlotOffer.objects.filter(doctor=doctor, starts_at__lt=hi, ends_at__gt=lo).filter(
        Q(status="awaiting_doctor", decide_by__gt=now) | Q(status="offered", expires_at__gt=now))
    return sorted([(a.starts_at.astimezone(TZ), a.ends_at.astimezone(TZ)) for a in rows]
                  + [(o.starts_at.astimezone(TZ), o.ends_at.astimezone(TZ)) for o in held])


def doctor_cards(clinic, now=None):
    """Two queries in total (doctors, and who is in a session), however many doctors there are."""
    now = now or timezone.now()
    hours = hours_for(clinic)
    busy_ids = set(Appointment.objects.filter(clinic=clinic, status="in_session").values_list("doctor_id", flat=True))
    cards = []
    for d in Doctor.objects.filter(clinic=clinic).order_by("id"):
        running = [(now - timedelta(seconds=1), now + timedelta(hours=2))] if d.pk in busy_ids else []
        cards.append({"id": d.pk, "name": d.name, "role": d.specialty, "tone": ("blue", "lilac", "green")[d.pk % 3],
                      "initials": "".join(w[0] for w in d.name.replace("Dr.", "").split()[:2]).upper(),
                      "status": doctor_status(now, running, hours)})
    return cards


def doctor_status_of(doctor, now=None):
    now = now or timezone.now()
    running = [(now - timedelta(seconds=1), now + timedelta(hours=2))] if doctor.appointments.filter(status="in_session").exists() else []
    return doctor_status(now, running, hours_for(doctor.clinic))


def _doctor_in(clinic, doctor_id):
    d = Doctor.objects.filter(pk=_int(doctor_id), clinic=clinic).first()
    if not d:
        raise NotFound("We couldn't find that doctor.")
    return d


def patient_day(patient, doctor_id, day, now=None):
    doc = _doctor_in(patient.clinic, doctor_id)
    h = hours_for(patient.clinic)
    taken = busy(doc, day)
    grid = day_grid(day, visit_kind(patient), taken, h, now=now)
    return {"closed": day.weekday() not in h.days, "open": h.open.strftime("%H:%M"), "close": h.close.strftime("%H:%M"),
            "lunch": [h.lunch_start.strftime("%H:%M"), h.lunch_end.strftime("%H:%M")],
            "busy": [{"start": a.strftime("%H:%M"), "end": b.strftime("%H:%M")} for a, b in taken],  # times only, never names
            "slots": [{"start": s.start.isoformat(), "end": s.end.isoformat(), "state": s.state} for s in grid if s.state in ("open", "booked")]}


def book(patient, doctor_id, start_iso, now=None):
    if patient.status != "active":
        raise BookingError("Please contact the clinic to book a visit.")
    doc = _doctor_in(patient.clinic, doctor_id)
    kind = visit_kind(patient)
    try:
        start = datetime.fromisoformat(str(start_iso))
    except ValueError:
        raise BookingError("That time isn't valid.")
    if start.tzinfo is None:
        raise BookingError("That time isn't valid.")
    taken = "Sorry, that time was just taken. Please pick another."
    try:
        with transaction.atomic():
            Doctor.objects.select_for_update().get(pk=doc.pk)  # one booking at a time per doctor
            ok = any(s.start == start and s.state == "open"
                     for s in day_grid(start.astimezone(TZ).date(), kind, busy(doc, start.astimezone(TZ).date()), hours_for(patient.clinic), now=now))
            if not ok:
                raise BookingError(taken)
            appt = Appointment.objects.create(clinic=patient.clinic, doctor=doc, patient=patient, kind=kind, starts_at=start,
                                              ends_at=start + timedelta(minutes=VISIT_MINUTES[kind]))
    except IntegrityError:  # PostgreSQL's no-overlap rule caught a race
        raise BookingError(taken)
    return appt


def cancel(patient, appt_id, actor, now=None):
    now = now or timezone.now()
    with transaction.atomic():
        a = Appointment.objects.select_for_update().filter(pk=_int(appt_id), patient=patient, status="booked").first()
        if not a:
            raise NotFound("We couldn't find that booking.")
        if not can_cancel(a.starts_at, now):
            raise BookingError(f"Cancellations close {CANCEL_HOURS} hours before the visit. Please call the clinic.")
        a.status, a.cancelled_at, a.cancel_reason = "cancelled", now, "Cancelled by patient"
        a.save()
    audit.record(actor, "appointment_cancelled", f"appointment:{a.pk}", patient.clinic)
    from . import waitlist
    waitlist.on_slot_freed(a, now)


def mine(patient, now=None):
    now = now or timezone.now()
    rows = Appointment.objects.filter(patient=patient, status__in=("booked", "checked_in"), ends_at__gt=now).select_related("doctor").order_by("starts_at")
    return [{"id": a.pk, "doctor": a.doctor.name, "kind": a.kind, "start": _iso(a.starts_at), "end": _iso(a.ends_at),
             "can_cancel": a.status == "booked" and can_cancel(a.starts_at, now)} for a in rows]


# ======================= doctor side =======================
def _own(doctor, aid):
    a = (Appointment.objects.select_related("patient", "doctor").filter(pk=_int(aid), doctor=doctor, clinic=doctor.clinic)
         .exclude(status="cancelled").first())
    if not a:
        raise NotFound("We couldn't find that appointment.")
    return a


def day_appts(doctor, day):
    lo, hi = _day_bounds(day)
    rows = (Appointment.objects.filter(doctor=doctor, starts_at__gte=lo, starts_at__lt=hi).exclude(status="cancelled")
            .select_related("patient").order_by("starts_at"))
    return [{"id": a.pk, "start": _iso(a.starts_at), "end": _iso(a.ends_at), "kind": a.kind, "status": a.status,
             "patient": a.patient.full_name, "patient_id": a.patient_id} for a in rows]


def _session(a):
    r = SessionRecord.objects.filter(appointment=a).first()
    if not r:
        return {"fields": {}, "meds": [], "followup": "", "weeks": "", "started_at": None, "signed_at": None, "addenda": []}
    return {"fields": r.notes, "meds": r.meds, "followup": r.followup, "weeks": r.weeks, "started_at": _iso(r.started_at),
            "signed_at": _iso(r.signed_at),
            "addenda": [{"at": _iso(x.created_at), "text": x.text} for x in r.addenda.order_by("created_at")]}


def _history(doctor, a):
    done = (Appointment.objects.filter(doctor=doctor, patient=a.patient, status="completed", record__signed_at__isnull=False)
            .exclude(pk=a.pk).select_related("record").order_by("-starts_at"))
    out = []
    for x in done:
        n = x.record.notes
        weeks = x.record.weeks
        out.append({"date": x.starts_at.astimezone(TZ).date().isoformat(), "kind": x.kind,
                    "summary": (n.get("plan") or n.get("complaint") or n.get("changes") or "Visit completed.")[:160],
                    "meds": x.record.meds, "followup": f"Review in {weeks} weeks" if weeks else x.record.followup[:120]})
    return out


def detail(doctor, aid, actor):
    a = _own(doctor, aid)
    audit.record(actor, "record_viewed", f"appointment:{a.pk}", doctor.clinic)
    p, hist = a.patient, _history(doctor, a)
    return {"id": a.pk, "kind": a.kind, "status": a.status, "start": _iso(a.starts_at), "end": _iso(a.ends_at),
            "minutes": VISIT_MINUTES[a.kind], "now": _iso(timezone.now()),
            "patient": {"id": p.pk, "name": p.full_name, "phone": p.phone, "allergies": p.allergies, "status": p.status},
            "history": hist, "history_count": len(hist), "session": _session(a)}


def set_status(doctor, aid, action, actor):
    moves = {"checkin": ("booked",), "start": ("booked", "checked_in"), "noshow": ("booked", "checked_in")}
    with transaction.atomic():
        Doctor.objects.select_for_update().get(pk=doctor.pk)
        a = _own(doctor, aid)
        if action not in moves or a.status not in moves[action]:
            raise BookingError(f"That can't be done while the visit is {a.status.replace('_', ' ')}.")
        if action == "start":
            if Appointment.objects.filter(doctor=doctor, status="in_session").exists():
                raise BookingError("Finish the session that's already running first.")
            SessionRecord.objects.get_or_create(appointment=a, defaults={"started_at": timezone.now()})
        a.status = {"checkin": "checked_in", "start": "in_session", "noshow": "no_show"}[action]
        a.save()
    audit.record(actor, {"checkin": "checked_in", "start": "session_started", "noshow": "marked_no_show"}[action], f"appointment:{a.pk}", doctor.clinic)


def save_notes(doctor, aid, fields, meds, followup, weeks):
    a = _own(doctor, aid)
    if a.status != "in_session":
        raise BookingError("Start the session before writing notes.")
    r = SessionRecord.objects.get_or_create(appointment=a, defaults={"started_at": timezone.now()})[0]
    r.notes_json = json.dumps({k: _clip(v) for k, v in (fields or {}).items() if k in FIELD_KEYS})
    r.meds_json = json.dumps([{"name": _clip(m.get("name"), 120), "dose": _clip(m.get("dose"), 60), "how": _clip(m.get("how"), 160)}
                              for m in (meds or [])[:20] if isinstance(m, dict) and str(m.get("name", "")).strip()])
    r.followup, r.weeks = _clip(followup), _clip(weeks, 10)
    try:
        r.save()
    except PermissionError as e:
        raise BookingError(str(e))


def sign(doctor, aid, actor):
    with transaction.atomic():
        a = _own(doctor, aid)
        if a.status != "in_session":
            raise BookingError("Only a running session can be signed.")
        r, now = SessionRecord.objects.get_or_create(appointment=a, defaults={"started_at": timezone.now()})[0], timezone.now()
        r.signed_at, r.signed_by = now, actor.user
        r.save()
        a.status = "completed"
        a.save()
        if a.kind == "first" and r.notes.get("allergies"):
            a.patient.allergies = r.notes["allergies"]
            a.patient.save()
    audit.record(actor, "notes_signed", f"appointment:{a.pk}", doctor.clinic)


def add_addendum(doctor, aid, text, actor):
    a = _own(doctor, aid)
    r = SessionRecord.objects.filter(appointment=a, signed_at__isnull=False).first()
    if a.status != "completed" or not r:
        raise BookingError("Addenda can only be added to signed notes.")
    if not str(text or "").strip():
        raise BookingError("Write the correction before saving it.")
    Addendum.objects.create(record=r, text=_clip(text), author=actor.user)
    audit.record(actor, "addendum_added", f"appointment:{a.pk}", doctor.clinic)


def discharge(doctor, patient_id, reason, actor):
    now = timezone.now()
    with transaction.atomic():
        pid = _int(patient_id)
        if not Patient.objects.filter(pk=pid, clinic=doctor.clinic, appointments__doctor=doctor).exists():
            raise NotFound("We couldn't find that patient.")
        p = Patient.objects.select_for_update().get(pk=pid)
        if reason not in DISCHARGE_REASONS:
            raise BookingError("Choose a reason: left the practice, or deceased.")
        if p.status != "active":
            raise BookingError("This patient has already been discharged.")
        if p.appointments.filter(status="in_session").exists():
            raise BookingError("End the current session before discharging this patient.")
        p.status = reason
        p.save()
        PatientEvent.objects.create(patient=p, to_status=reason, reason=DISCHARGE_REASONS[reason], by=actor.user)
        freed = p.appointments.filter(status__in=("booked", "checked_in"), starts_at__gt=now).update(
            status="cancelled", cancelled_at=now, cancel_reason=f"Patient discharged: {DISCHARGE_REASONS[reason]}")
    audit.record(actor, "patient_discharged", f"patient:{p.pk}", doctor.clinic)
    return freed
