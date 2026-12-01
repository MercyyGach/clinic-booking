"""Front-desk and clinic-admin actions. These never return clinical notes, medicines or allergies."""
import re
import secrets
from datetime import timedelta

from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from . import accounts, audit, notify, services, waitlist
from .engine import TZ
from .models import Appointment, Doctor, Patient, User
from .services import BookingError, Invalid, NotFound

CANCEL_REASONS = {"patient_request": "Patient asked to cancel", "clinic": "Clinic had to cancel", "other": "Other"}


def _username(name):
    base = re.sub(r"[^a-z]", "", name.lower())[:12] or "user"
    while True:
        u = f"{base}{secrets.randbelow(10000):04d}"
        if not User.objects.filter(username=u).exists():
            return u


def _new_user(clinic, role, name, email, phone):
    name = (name or "").strip()
    email = (email or "").strip().lower()
    phone = accounts.normalise_phone(phone or "")
    if not name:
        raise Invalid("Please enter a name.")
    if not phone:
        raise Invalid("Please enter a valid phone number, for example 0712 345 678.")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise Invalid("That email address doesn't look right.")
    if User.objects.filter(Q(phone=phone) | Q(email=email or None)).exists():
        raise BookingError("That phone number or email is already registered. Ask them to sign in, or contact support.")
    u = User(username=_username(name), role=role, clinic=clinic, email=email or None, phone=phone)
    u.set_unusable_password()
    u.save()
    return u


def _invite(user, what):
    how = notify.send(user, f"Set up your {what} account",
                      f"Welcome. Use this link to choose your password (it works once, for {accounts.ACTIVATION_DAYS} days): {accounts.activation_link(user)}",
                      sms_only_if_no_email=True)
    return how


# ---------- registering people ----------
def register_patient(clinic, actor, name, phone, email, consent):
    if consent is not True:
        raise Invalid("Please confirm the patient has been told how their information is used and agrees to it.")
    u = _new_user(clinic, "patient", name, email, phone)
    p = Patient.objects.create(clinic=clinic, user=u, full_name=name.strip(), phone=u.phone, email=u.email or "",
                               consent_recorded_at=timezone.now(), consent_recorded_by=actor.user)
    audit.record(actor, "patient_registered", f"patient:{p.pk}", clinic)
    return {"id": p.pk, "name": p.full_name, "invite": _invite(u, "patient")}


def add_team_member(clinic, actor, role, name, email, phone, specialty):
    if role not in ("doctor", "receptionist"):
        raise Invalid("Choose doctor or receptionist.")
    if not (email or "").strip():
        raise Invalid("Staff need an email address for sign-in codes.")
    u = _new_user(clinic, role, name, email, phone)
    if role == "doctor":
        Doctor.objects.create(clinic=clinic, user=u, name=name.strip(), specialty=(specialty or "").strip()[:120])
    audit.record(actor, "team_member_added", f"user:{u.pk}", clinic)
    return {"id": u.pk, "name": name.strip(), "role": role, "invite": _invite(u, "staff")}


def team(clinic):
    rows = User.objects.filter(clinic=clinic, role__in=("doctor", "receptionist", "clinic_admin")).order_by("role", "username")
    names = {d.user_id: d for d in Doctor.objects.filter(clinic=clinic)}
    return [{"name": names[u.pk].name if u.pk in names else u.get_username(), "role": u.role, "email": u.email or "",
             "specialty": names[u.pk].specialty if u.pk in names else ""} for u in rows]


# ---------- front desk ----------
def _patient_in(clinic, pid):
    p = Patient.objects.filter(pk=services._int(pid), clinic=clinic).first()
    if not p:
        raise NotFound("We couldn't find that patient.")
    return p


def search_patients(clinic, q):
    q = (q or "").strip()
    if len(q) < 2:
        return []
    digits = re.sub(r"\D", "", q)
    cond = Q(full_name__icontains=q) | (Q(phone__contains=digits[-9:]) if len(digits) >= 4 else Q(pk__in=[]))
    rows = (Patient.objects.filter(cond, clinic=clinic).annotate(seen=Exists(Appointment.objects.filter(patient=OuterRef("pk"), status="completed")))
            .order_by("full_name")[:15])
    return [{"id": p.pk, "name": p.full_name, "phone": p.phone, "status": p.status, "kind": "follow_up" if p.seen else "first"} for p in rows]


def board(clinic, day):
    lo, hi = services._day_bounds(day)
    rows = (Appointment.objects.filter(clinic=clinic, starts_at__gte=lo, starts_at__lt=hi).exclude(status="cancelled")
            .select_related("patient", "doctor").order_by("starts_at"))
    return [{"id": a.pk, "start": services._iso(a.starts_at), "end": services._iso(a.ends_at), "kind": a.kind, "status": a.status,
             "patient": a.patient.full_name, "phone": a.patient.phone, "doctor": a.doctor.name, "doctor_id": a.doctor_id} for a in rows]


def _appt_in(clinic, aid):
    a = Appointment.objects.filter(pk=services._int(aid), clinic=clinic).select_related("patient__user", "doctor").first()
    if not a:
        raise NotFound("We couldn't find that appointment.")
    return a


def check_in(clinic, aid, actor):
    a = _appt_in(clinic, aid)
    if a.status != "booked":
        raise BookingError("Only booked visits can be checked in.")
    a.status = "checked_in"
    a.save()
    audit.record(actor, "checked_in", f"appointment:{a.pk}", clinic)


def cancel(clinic, aid, reason, actor, now=None):
    now = now or timezone.now()
    a = _appt_in(clinic, aid)
    if a.status not in ("booked", "checked_in"):
        raise BookingError("That visit can't be cancelled.")
    if reason not in CANCEL_REASONS:
        raise Invalid("Please choose a reason.")
    a.status, a.cancelled_at, a.cancel_reason = "cancelled", now, CANCEL_REASONS[reason]
    a.save()  # staff may cancel at any time; the 12-hour rule is for patients
    audit.record(actor, "appointment_cancelled_by_staff", f"appointment:{a.pk}", clinic)
    if a.patient.user:
        notify.send(a.patient.user, "Your visit was cancelled", f"Your visit with {a.doctor.name} on {waitlist._when(a.starts_at)} was cancelled. Please call the clinic to rebook.")
    waitlist.on_slot_freed(a, now)


def day_for(clinic, patient_id, doctor_id, day):
    return services.patient_day(_patient_in(clinic, patient_id), doctor_id, day)


def book_for(clinic, patient_id, doctor_id, start_iso, actor):
    p = _patient_in(clinic, patient_id)
    a = services.book(p, doctor_id, start_iso)
    audit.record(actor, "appointment_booked_by_staff", f"appointment:{a.pk}", clinic)
    if p.user:
        notify.send(p.user, "Your visit is booked", f"You're booked with {a.doctor.name} on {waitlist._when(a.starts_at)}.")
    return a


# ---------- clinic admin ----------
def reports(clinic, days=30, now=None):
    now = now or timezone.now()
    since = now - timedelta(days=days)
    qs = Appointment.objects.filter(clinic=clinic, starts_at__gte=since, starts_at__lte=now)
    by = {r["status"]: r["n"] for r in qs.values("status").annotate(n=Count("id"))}
    seen = by.get("completed", 0) + by.get("no_show", 0)
    reasons = {r["cancel_reason"] or "Not recorded": r["n"] for r in qs.filter(status="cancelled").values("cancel_reason").annotate(n=Count("id"))}
    docs = [{"doctor": r["doctor__name"], "visits": r["n"]} for r in
            qs.filter(status="completed").values("doctor__name").annotate(n=Count("id")).order_by("-n")]
    return {"days": days, "total": qs.count(), "completed": by.get("completed", 0), "no_show": by.get("no_show", 0),
            "cancelled": by.get("cancelled", 0), "no_show_rate": round(100 * by.get("no_show", 0) / seen) if seen else 0,
            "cancel_reasons": reasons, "by_doctor": docs}
