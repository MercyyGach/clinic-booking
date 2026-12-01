"""Dashboard cards for every role. Counts and names only; clinic staff and the superadmin never get clinical notes here."""
from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone

from . import services, waitlist
from .engine import TZ
from .models import ACTIVE_STATUSES, Appointment, Clinic, Doctor, Patient, SlotOffer, User


def _card(key, label, value, hint="", tone="blue"):
    return {"key": key, "label": label, "value": value, "hint": hint, "tone": tone}


def _today_counts(qs, lo, hi):
    """One query: how many visits today in each status."""
    return {r["status"]: r["n"] for r in qs.filter(starts_at__gte=lo, starts_at__lt=hi).values("status").annotate(n=Count("id"))}


def doctor_cards(doctor, now=None):
    now = now or timezone.now()
    day = now.astimezone(TZ).date()
    lo, hi = services._day_bounds(day)
    mine = Appointment.objects.filter(doctor=doctor)
    by = _today_counts(mine, lo, hi)
    total_today = sum(n for s, n in by.items() if s != "cancelled")
    nxt = (mine.filter(status__in=("booked", "checked_in"), ends_at__gt=now).select_related("patient").order_by("starts_at").first())
    patients = Patient.objects.filter(pk__in=mine.exclude(status="cancelled").values("patient_id")).count()
    week = mine.filter(status="booked", starts_at__gt=now, starts_at__lt=now + timedelta(days=7)).count()
    offers = SlotOffer.objects.filter(doctor=doctor, status="awaiting_doctor", decide_by__gt=now).count()
    nxt_txt = f"{nxt.patient.full_name} · {services._iso(nxt.starts_at)[11:16]}" if nxt else "Nothing coming up"
    return [
        _card("today", "Visits today", total_today, f"{by.get('completed', 0)} done", "blue"),
        _card("waiting", "Waiting now", by.get("checked_in", 0), "Checked in, not yet seen", "sage"),
        _card("next", "Next visit", nxt_txt if nxt else "None", (services._iso(nxt.starts_at)[:10] if nxt else ""), "lilac"),
        _card("patients", "My patients", patients, "Everyone you have seen or booked", "blue"),
        _card("week", "Booked this week", week, "Next 7 days", "sage"),
        _card("offers", "Freed times", offers, "Waiting for your decision", "lilac"),
    ]


def patient_cards(patient, now=None):
    now = now or timezone.now()
    mine = Appointment.objects.filter(patient=patient)
    up = list(mine.filter(status__in=("booked", "checked_in"), ends_at__gt=now).select_related("doctor").order_by("starts_at")[:50])
    done = mine.filter(status="completed").count()
    last = mine.filter(status="completed").order_by("-starts_at").values_list("starts_at", flat=True).first()
    nxt = up[0] if up else None
    return [
        _card("next", "Next visit", services._iso(nxt.starts_at)[:10] if nxt else "None booked",
              f"{services._iso(nxt.starts_at)[11:16]} with {nxt.doctor.name}" if nxt else "Pick a time below", "blue"),
        _card("upcoming", "Upcoming visits", len(up), "Booked and waiting", "sage"),
        _card("done", "Visits completed", done, f"Last on {services._iso(last)[:10]}" if last else "No visits yet", "lilac"),
        _card("waitlist", "On the waitlist", len(waitlist.mine(patient, now)), "We'll tell you if a time opens", "blue"),
        _card("offers", "Offers for you", len(waitlist.offers_for(patient, now)), "Times a doctor offered you", "sage"),
    ]


def staff_cards(clinic, role, now=None):
    now = now or timezone.now()
    day = now.astimezone(TZ).date()
    lo, hi = services._day_bounds(day)
    by = _today_counts(Appointment.objects.filter(clinic=clinic), lo, hi)
    total = sum(n for s, n in by.items() if s != "cancelled")
    cards = [
        _card("today", "Visits today", total, f"{by.get('cancelled', 0)} cancelled", "blue"),
        _card("waiting", "Waiting now", by.get("checked_in", 0) + by.get("in_session", 0), "Checked in or with a doctor", "sage"),
        _card("done", "Completed today", by.get("completed", 0), f"{by.get('no_show', 0)} no-shows", "lilac"),
        _card("doctors", "Doctors", Doctor.objects.filter(clinic=clinic).count(), "On the team", "blue"),
        _card("patients", "Patients", Patient.objects.filter(clinic=clinic).count(), "Registered here", "sage"),
    ]
    if role == "clinic_admin":
        since = now - timedelta(days=30)
        month = Appointment.objects.filter(clinic=clinic, starts_at__gte=since, starts_at__lte=now)
        agg = month.aggregate(done=Count("id", filter=Q(status="completed")), ns=Count("id", filter=Q(status="no_show")))
        seen = agg["done"] + agg["ns"]
        cards += [_card("rate", "No-show rate", f"{round(100 * agg['ns'] / seen) if seen else 0}%", "Last 30 days", "lilac"),
                  _card("newpat", "New patients", Patient.objects.filter(clinic=clinic, user__date_joined__gte=since).count(), "Last 30 days", "blue")]
    return cards


def superadmin_overview(now=None):
    now = now or timezone.now()
    clinics = list(Clinic.objects.annotate(
        n_doctors=Count("doctors", distinct=True), n_patients=Count("patients", distinct=True)).order_by("name"))
    upcoming = {r["clinic_id"]: r["n"] for r in Appointment.objects.filter(status__in=ACTIVE_STATUSES, ends_at__gt=now).values("clinic_id").annotate(n=Count("id"))}
    cards = [_card("clinics", "Clinics", len(clinics), "On Clinique", "blue"),
             _card("doctors", "Doctors", sum(c.n_doctors for c in clinics), "Across all clinics", "sage"),
             _card("patients", "Patients", sum(c.n_patients for c in clinics), "Across all clinics", "lilac"),
             _card("upcoming", "Upcoming visits", sum(upcoming.values()), "Booked everywhere", "blue"),
             _card("users", "Accounts", User.objects.count(), "All roles", "sage")]
    return cards, [{"name": c.name, "slug": c.slug, "doctors": c.n_doctors, "patients": c.n_patients, "upcoming": upcoming.get(c.pk, 0)} for c in clinics]
