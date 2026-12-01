"""The doctor's own patients: search and filter them, and open a patient's full history.

A doctor reaches a patient if that patient has had (or has booked) a visit with them. Every function here is scoped to the
signed-in doctor and their clinic, and every view of a record is written to the audit log.
"""
import re
from datetime import timedelta

from django.db.models import Count, F, Max, Min, Q
from django.utils import timezone

from . import audit
from .engine import TZ
from .models import ACTIVE_STATUSES, Appointment, Patient
from .services import NotFound, _int, _iso

# Labels for the notes fields, in the order they were written on the form.
FIELD_LABELS = {
    "first": [("complaint", "What brought the patient in"), ("hpi", "History of this problem"), ("pmh", "Past medical history and surgeries"),
              ("allergies", "Allergies"), ("curmeds", "Medicines taken before this visit"), ("family", "Family history"),
              ("exam", "Examination findings"), ("plan", "Assessment and plan")],
    "follow_up": [("changes", "What changed since the last visit"), ("adherence", "Taking medicines as prescribed"),
                  ("effects", "Side effects or new symptoms"), ("exam", "Targeted examination or measurements"), ("plan", "Assessment and plan")],
}
LIMIT = 25
MAX_EXPORT = 500
NO_ALLERGY = {"", "none", "none known", "nil", "no known allergies", "nkda"}


def my_patient_ids(doctor):
    return Appointment.objects.filter(doctor=doctor).exclude(status="cancelled").values("patient_id")


def _annotated(doctor, now):
    mine = Q(appointments__doctor=doctor)
    return Patient.objects.filter(clinic=doctor.clinic, pk__in=my_patient_ids(doctor)).annotate(
        n_done=Count("appointments", filter=mine & Q(appointments__status="completed")),
        last_visit=Max("appointments__starts_at", filter=mine & Q(appointments__status="completed")),
        next_visit=Min("appointments__starts_at", filter=mine & Q(appointments__status__in=ACTIVE_STATUSES, appointments__starts_at__gt=now)),
    )


def _has_allergy(text):
    return (text or "").strip().lower().rstrip(".") not in NO_ALLERGY


def my_patients(doctor, q="", status="any", show="all", seen="any", sort="name", offset=0, limit=LIMIT, now=None):
    now = now or timezone.now()
    qs = _annotated(doctor, now)
    q = (q or "").strip()
    if q:
        digits = re.sub(r"\D", "", q)
        cond = Q(full_name__icontains=q) | Q(email__icontains=q)
        if len(digits) >= 3:
            cond |= Q(phone__contains=digits[-9:])
        qs = qs.filter(cond)
    if status in ("active", "left", "deceased"):
        qs = qs.filter(status=status)
    qs = {"upcoming": lambda s: s.filter(next_visit__isnull=False), "none": lambda s: s.filter(next_visit__isnull=True),
          "returning": lambda s: s.filter(n_done__gt=0), "new": lambda s: s.filter(n_done=0)}.get(show, lambda s: s)(qs)
    qs = {"30": lambda s: s.filter(last_visit__gte=now - timedelta(days=30)), "90": lambda s: s.filter(last_visit__gte=now - timedelta(days=90)),
          "older": lambda s: s.filter(last_visit__lt=now - timedelta(days=90)), "never": lambda s: s.filter(last_visit__isnull=True)}.get(seen, lambda s: s)(qs)
    order = {"recent": [F("last_visit").desc(nulls_last=True), "full_name"], "next": [F("next_visit").asc(nulls_last=True), "full_name"]}.get(sort, ["full_name", "id"])
    total = qs.count()
    rows = list(qs.order_by(*order)[max(0, offset):max(0, offset) + limit])
    return {"total": total, "has_more": offset + limit < total, "patients": [
        {"id": p.pk, "name": p.full_name, "phone": p.phone, "email": p.email, "status": p.status, "visits": p.n_done,
         "last_visit": _iso(p.last_visit)[:10] if p.last_visit else None, "next_visit": _iso(p.next_visit) if p.next_visit else None,
         "allergy": _has_allergy(p.allergies)} for p in rows]}


def _visit(a):
    r = getattr(a, "record", None) if hasattr(a, "record") else None
    notes = r.notes if r else {}
    labels = FIELD_LABELS[a.kind]
    known = {k for k, _ in labels}
    fields = [{"key": k, "label": lbl, "value": notes[k]} for k, lbl in labels if notes.get(k)]
    fields += [{"key": k, "label": k.replace("_", " ").capitalize(), "value": v} for k, v in notes.items() if k not in known and v]
    return {"id": a.pk, "date": _iso(a.starts_at)[:10], "start": _iso(a.starts_at), "end": _iso(a.ends_at), "kind": a.kind, "status": a.status,
            "signed_at": _iso(r.signed_at) if r else None, "fields": fields, "meds": r.meds if r else [],
            "followup": r.followup if r else "", "weeks": r.weeks if r else "",
            "addenda": [{"at": _iso(x.created_at), "text": x.text} for x in r.addenda.all()] if r else []}


def _profiles(doctor, patients, now):
    """Full histories for several patients with a fixed number of queries."""
    ids = [p.pk for p in patients]
    by = {i: [] for i in ids}
    appts = (Appointment.objects.filter(doctor=doctor, patient_id__in=ids).exclude(status="cancelled")
             .select_related("record").prefetch_related("record__addenda").order_by("-starts_at"))
    for a in appts:
        by[a.patient_id].append(a)
    out = []
    for p in patients:
        mine = by[p.pk]
        history = [_visit(a) for a in mine if a.status in ("completed", "no_show")]
        upcoming = [{"id": a.pk, "start": _iso(a.starts_at), "end": _iso(a.ends_at), "kind": a.kind, "status": a.status}
                    for a in reversed(mine) if a.status in ACTIVE_STATUSES and a.ends_at > now]
        done = [v for v in history if v["status"] == "completed"]
        meds = next((v["meds"] for v in done if v["meds"]), [])
        out.append({"patient": {"id": p.pk, "name": p.full_name, "phone": p.phone, "email": p.email, "allergies": p.allergies, "status": p.status,
                                "consent_at": _iso(p.consent_recorded_at)[:10] if p.consent_recorded_at else None},
                    "stats": {"visits": len(done), "no_shows": sum(1 for v in history if v["status"] == "no_show"),
                              "first_seen": done[-1]["date"] if done else None, "last_visit": done[0]["date"] if done else None,
                              "next_visit": upcoming[0]["start"] if upcoming else None},
                    "current_meds": meds, "history": history, "upcoming": upcoming})
    return out


def patient_profile(doctor, pid, actor, now=None):
    now = now or timezone.now()
    p = Patient.objects.filter(pk=_int(pid), clinic=doctor.clinic, pk__in=my_patient_ids(doctor)).first()
    if not p:
        raise NotFound("We couldn't find that patient.")
    audit.record(actor, "patient_record_viewed", f"patient:{p.pk}", doctor.clinic)
    return _profiles(doctor, [p], now)[0]


def export_profiles(doctor, patient_id, actor, now=None):
    """The data behind a PDF report: one patient, or all of this doctor's patients."""
    now = now or timezone.now()
    if patient_id in (None, "", "all"):
        pats = list(Patient.objects.filter(clinic=doctor.clinic, pk__in=my_patient_ids(doctor)).order_by("full_name")[:MAX_EXPORT])
        resource = "patients:all"
    else:
        p = Patient.objects.filter(pk=_int(patient_id), clinic=doctor.clinic, pk__in=my_patient_ids(doctor)).first()
        if not p:
            raise NotFound("We couldn't find that patient.")
        pats, resource = [p], f"patient:{p.pk}"
    audit.record(actor, "report_downloaded", resource, doctor.clinic)
    return _profiles(doctor, pats, now)
