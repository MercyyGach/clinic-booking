from datetime import timedelta

from django.test import Client
from django.utils import timezone

from scheduling import audit
from scheduling.models import AuditLog
from .helpers import WorldTest, client_for, post, sign_in


class AuditTrail(WorldTest):
    def test_viewing_a_record_is_logged_with_who_what_and_where(self):
        a = self.appt(self.ann, self.brian)
        client_for(self.ann.user).get(f"/api/doctor/appt/?id={a.pk}", REMOTE_ADDR="10.1.2.3")
        e = AuditLog.objects.get(action="record_viewed")
        self.assertEqual((e.actor_id, e.resource, e.ip, e.clinic_id), (self.ann.user_id, f"appointment:{a.pk}", "10.1.2.3", self.A.pk))

    def test_sign_in_sign_out_and_clinical_actions_are_logged(self):
        c = Client()
        sign_in(c, "ann")
        a = self.appt(self.ann, self.brian)
        post(c, "/api/doctor/action/", {"id": a.pk, "action": "start"})
        post(c, "/api/doctor/action/", {"id": a.pk, "action": "sign"})
        post(c, "/api/auth/logout/", {})
        actions = list(AuditLog.objects.order_by("id").values_list("action", flat=True))
        for needed in ("login", "session_started", "notes_signed", "logout"):
            self.assertIn(needed, actions)

    def test_chain_is_valid_then_detects_edits_and_deletions(self):
        a = self.appt(self.ann, self.brian)
        c = client_for(self.ann.user)
        for _ in range(3):
            c.get(f"/api/doctor/appt/?id={a.pk}")
        self.assertEqual(audit.verify_chain(), (True, None))
        mid = AuditLog.objects.order_by("id")[1]
        original = mid.ip
        AuditLog.objects.filter(pk=mid.pk).update(ip="6.6.6.6")                 # someone edits the database directly
        self.assertEqual(audit.verify_chain(), (False, mid.pk))
        AuditLog.objects.filter(pk=mid.pk).update(ip=original)
        self.assertEqual(audit.verify_chain(), (True, None))
        last = AuditLog.objects.order_by("-id").first()
        AuditLog.objects.filter(pk=last.pk).delete()                             # the newest entry is removed
        self.assertFalse(audit.verify_chain()[0])

    def test_entries_cannot_be_edited_or_deleted_through_the_app(self):
        audit.record(audit.Actor(self.ann.user, "1.1.1.1"), "x")
        e = AuditLog.objects.get()
        e.ip = "2.2.2.2"
        with self.assertRaises(PermissionError):
            e.save()
        with self.assertRaises(PermissionError):
            e.delete()
