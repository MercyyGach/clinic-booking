"""Tamper-evident audit trail: each entry's hash covers the previous entry's hash."""
import hashlib
from collections import namedtuple

from django.db import transaction
from django.utils import timezone

from .models import AuditHead, AuditLog

Actor = namedtuple("Actor", "user ip")
ZERO = "0" * 64


def actor_from(request):
    return Actor(request.user if request.user.is_authenticated else None, request.META.get("REMOTE_ADDR", ""))


def _digest(prev, at, actor_id, action, resource, ip, clinic_id):
    raw = f"{prev}|{at.isoformat()}|{actor_id}|{action}|{resource}|{ip}|{clinic_id}"
    return hashlib.sha256(raw.encode()).hexdigest()


def record(actor, action, resource="", clinic=None):
    user = actor.user if actor else None
    clinic = clinic or (user.clinic if user else None)
    with transaction.atomic():
        head, _ = AuditHead.objects.select_for_update().get_or_create(pk=1, defaults={"last_hash": ZERO})
        at = timezone.now()
        h = _digest(head.last_hash, at, user.pk if user else None, action, resource, actor.ip if actor else "", clinic.pk if clinic else None)
        AuditLog.objects.create(clinic=clinic, actor=user, action=action, resource=resource, ip=actor.ip if actor else "",
                                at=at, prev_hash=head.last_hash, hash=h)
        head.last_hash = h
        head.save()


def verify_chain():
    """Returns (True, None) if untouched, or (False, id_of_first_bad_entry)."""
    prev = ZERO
    for e in AuditLog.objects.order_by("id"):
        ok = e.prev_hash == prev and e.hash == _digest(prev, e.at, e.actor_id, e.action, e.resource, e.ip, e.clinic_id)
        if not ok:
            return False, e.pk
        prev = e.hash
    head = AuditHead.objects.filter(pk=1).first()
    if head and head.last_hash != prev:
        return False, None  # entries were removed from the end
    return True, None
