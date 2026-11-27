"""Waitlist and freed-slot offers.

When a visit is cancelled and someone is waiting for that doctor on that day, the time is held for the
doctor's decision (15 minutes). The doctor either offers it to the next person in line (who then has 30
minutes to accept) or leaves it open. If nobody decides in time, the time simply returns to the public.
"""
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import audit, notify, services
from .engine import TZ, VISIT_MINUTES
from .models import Appointment, Doctor, SlotOffer, Waitlist

DECIDE_MINUTES, ACCEPT_MINUTES = 15, 30


def sweep(now=None):
    now = now or timezone.now()
    SlotOffer.objects.filter(status="awaiting_doctor", decide_by__lte=now).update(status="left_open")
    SlotOffer.objects.filter(status="offered", expires_at__lte=now).update(status="expired")


def _when(dt):
    return dt.astimezone(TZ).strftime("%A %d %B at %H:%M")


# ---------- patient: waiting list ----------
def join(patient, doctor_id, day, actor, now=None):
    now = now or timezone.now()
    doc = services._doctor_in(patient.clinic, doctor_id)
    if patient.status != "active":
        raise services.BookingError("Please contact the clinic.")
    if day < now.astimezone(TZ).date():
        raise services.Invalid("Choose a day that hasn't passed.")
    if day.weekday() not in services.hours_for(patient.clinic).days:
        raise services.Invalid("The clinic is closed that day.")
    w, _ = Waitlist.objects.get_or_create(patient=patient, doctor=doc, day=day, active=True)
    audit.record(actor, "waitlist_joined", f"waitlist:{w.pk}", patient.clinic)
    return w


def mine(patient, now=None):
    today = (now or timezone.now()).astimezone(TZ).date()
    rows = Waitlist.objects.filter(patient=patient, active=True, day__gte=today).select_related("doctor").order_by("day")
    return [{"id": w.pk, "doctor": w.doctor.name, "day": w.day.isoformat()} for w in rows]


def leave(patient, wid, actor):
    w = Waitlist.objects.filter(pk=services._int(wid), patient=patient, active=True).first()
    if not w:
        raise services.NotFound("We couldn't find that.")
    w.active = False
    w.save()
    audit.record(actor, "waitlist_left", f"waitlist:{w.pk}", patient.clinic)


# ---------- a visit was cancelled ----------
def on_slot_freed(appt, now=None):
    now = now or timezone.now()
    if appt.starts_at <= now:
        return None
    length = int((appt.ends_at - appt.starts_at).total_seconds() // 60)
    line = (Waitlist.objects.filter(doctor=appt.doctor, day=appt.starts_at.astimezone(TZ).date(), active=True, patient__status="active")
            .exclude(patient=appt.patient).select_related("patient").order_by("created_at", "id"))
    for w in line:  # first in line whose visit length fits the freed time
        if VISIT_MINUTES[services.visit_kind(w.patient)] <= length:
            return SlotOffer.objects.create(doctor=appt.doctor, patient=w.patient, waitlist=w, starts_at=appt.starts_at,
                                            ends_at=appt.ends_at, decide_by=now + timedelta(minutes=DECIDE_MINUTES))
    return None


# ---------- doctor: decide ----------
def pending_for_doctor(doctor, now=None):
    now = now or timezone.now()
    sweep(now)
    rows = SlotOffer.objects.filter(doctor=doctor, status="awaiting_doctor", decide_by__gt=now).select_related("patient").order_by("starts_at")
    return [{"id": o.pk, "start": services._iso(o.starts_at), "end": services._iso(o.ends_at), "patient": o.patient.full_name,
             "decide_by": services._iso(o.decide_by)} for o in rows]


def doctor_decide(doctor, offer_id, choice, actor, now=None):
    now = now or timezone.now()
    sweep(now)
    with transaction.atomic():
        o = (SlotOffer.objects.select_for_update(of=("self",)).filter(pk=services._int(offer_id), doctor=doctor, status="awaiting_doctor")
             .select_related("patient__user", "doctor").first())
        if not o:
            raise services.NotFound("That time is no longer waiting for your decision.")
        if choice == "offer":
            o.status, o.expires_at = "offered", now + timedelta(minutes=ACCEPT_MINUTES)
        elif choice == "leave":
            o.status = "left_open"
        else:
            raise services.Invalid("Choose to offer the time or leave it open.")
        o.save()
    audit.record(actor, "slot_offered" if choice == "offer" else "slot_left_open", f"offer:{o.pk}", doctor.clinic)
    if choice == "offer" and o.patient.user:
        notify.send(o.patient.user, "A time opened up for you",
                    f"{doctor.name} has offered you {_when(o.starts_at)}. Sign in to accept within {ACCEPT_MINUTES} minutes.")
    return o


# ---------- patient: accept or decline ----------
def offers_for(patient, now=None):
    now = now or timezone.now()
    sweep(now)
    rows = SlotOffer.objects.filter(patient=patient, status="offered", expires_at__gt=now).select_related("doctor").order_by("starts_at")
    return [{"id": o.pk, "doctor": o.doctor.name, "start": services._iso(o.starts_at), "end": services._iso(o.ends_at),
             "expires_at": services._iso(o.expires_at)} for o in rows]


def respond(patient, offer_id, accept, actor, now=None):
    now = now or timezone.now()
    sweep(now)
    gone = services.BookingError("That offer is no longer available.")
    try:
        with transaction.atomic():
            o = (SlotOffer.objects.select_for_update(of=("self",)).filter(pk=services._int(offer_id), patient=patient, status="offered", expires_at__gt=now)
                 .select_related("doctor").first())
            if not o:
                raise gone
            if not accept:
                o.status = "declined"
                o.save()
                audit.record(actor, "offer_declined", f"offer:{o.pk}", patient.clinic)
                return None
            Doctor.objects.select_for_update().get(pk=o.doctor_id)
            kind = services.visit_kind(patient)
            end = o.starts_at + timedelta(minutes=VISIT_MINUTES[kind])
            if Appointment.objects.filter(doctor=o.doctor, status__in=services.HOLDS_TIME, starts_at__lt=end, ends_at__gt=o.starts_at).exists():
                raise gone
            appt = Appointment.objects.create(clinic=patient.clinic, doctor=o.doctor, patient=patient, kind=kind, starts_at=o.starts_at, ends_at=end)
            o.status = "accepted"
            o.save()
            if o.waitlist:
                o.waitlist.active = False
                o.waitlist.save()
    except IntegrityError:
        raise gone
    audit.record(actor, "offer_accepted", f"appointment:{appt.pk}", patient.clinic)
    return appt
