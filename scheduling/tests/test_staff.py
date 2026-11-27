import re
from datetime import datetime, timedelta

from django.core import mail
from django.test import Client

from scheduling.engine import TZ
from scheduling.models import Appointment, AuditLog, Doctor, Patient, SessionRecord, User
from .helpers import PW, WorldTest, client_for, post, sign_in


class Registration(WorldTest):
    def register(self, who=None, **over):
        body = {"name": "Zawadi Mwita", "phone": "0733 111 222", "email": "zawadi@t.test", "consent": True, **over}
        return post(client_for(who or self.recep), "/api/staff/register/", body)

    def test_registration_records_consent_and_emails_an_activation_link(self):
        r = self.register()
        self.assertEqual((r.status_code, r.json()["invite"]), (201, "email"))
        p = Patient.objects.get(full_name="Zawadi Mwita")
        self.assertEqual((p.clinic_id, p.phone, p.consent_recorded_by_id), (self.A.pk, "+254733111222", self.recep.pk))
        self.assertIsNotNone(p.consent_recorded_at)
        self.assertFalse(p.user.has_usable_password())                     # nobody, including staff, knows a password
        self.assertIn("/activate/", mail.outbox[-1].body)
        self.assertEqual(mail.outbox[-1].to, ["zawadi@t.test"])

    def test_consent_and_valid_details_are_required(self):
        self.assertEqual(self.register(consent=False).status_code, 400)
        self.assertEqual(self.register(consent="yes").status_code, 400)
        self.assertEqual(self.register(phone="12").status_code, 400)
        self.assertEqual(self.register(name=" ").status_code, 400)
        self.assertEqual(self.register(email="not-an-email").status_code, 400)
        self.assertEqual(Patient.objects.filter(full_name="Zawadi Mwita").count(), 0)

    def test_duplicate_phone_or_email_is_refused_without_naming_a_clinic(self):
        self.assertEqual(self.register().status_code, 201)
        r = self.register(name="Other", email="x@t.test")
        self.assertEqual(r.status_code, 409)
        self.assertNotIn("Clinic", r.json()["error"])
        self.assertEqual(self.register(name="Other", phone="0744 000 000").status_code, 409)   # same email

    def test_patient_without_email_is_flagged_for_sms(self):
        r = self.register(email="")
        self.assertEqual(r.json()["invite"], "sms_pending")

    def test_activation_link_sets_a_password_once(self):
        self.register()
        link = re.search(r"/activate/[^/\s]+/", mail.outbox[-1].body).group(0)
        token = link.split("/")[2]
        page = Client().get(link)
        self.assertContains(page, "Choose your password")
        self.assertEqual(post(Client(), "/api/auth/activate/", {"token": token, "password": "short"}).status_code, 400)
        self.assertEqual(post(Client(), "/api/auth/activate/", {"token": token, "password": "password1234"}).status_code, 400)   # too common
        self.assertEqual(post(Client(), "/api/auth/activate/", {"token": token, "password": "Strong-New-Pass-77"}).status_code, 200)
        self.assertEqual(post(Client(), "/api/auth/activate/", {"token": token, "password": "Another-Pass-88!"}).status_code, 400)  # single use
        self.assertContains(Client().get(link), "expired or was already used")
        self.assertEqual(sign_in(Client(), "zawadi@t.test", "Strong-New-Pass-77").status_code, 200)

    def test_tampered_or_old_activation_links_are_refused(self):
        self.register()
        token = re.search(r"/activate/([^/\s]+)/", mail.outbox[-1].body).group(1)
        self.assertEqual(post(Client(), "/api/auth/activate/", {"token": token[:-3] + "xyz", "password": "Strong-New-Pass-77"}).status_code, 400)
        from unittest import mock
        import time
        with mock.patch("django.core.signing.time.time", return_value=time.time() + 4 * 86400):
            self.assertEqual(post(Client(), "/api/auth/activate/", {"token": token, "password": "Strong-New-Pass-77"}).status_code, 400)

    def test_only_staff_register_patients(self):
        for u in (self.amina.user, self.ann.user):
            self.assertEqual(post(client_for(u), "/api/staff/register/", {"name": "X", "phone": "0733 000 111", "consent": True}).status_code, 403)


class FrontDesk(WorldTest):
    def staff(self, who=None):
        return client_for(who or self.recep)

    def open_slot(self, patient, doctor):
        r = self.staff().get(f"/api/staff/day/?patient={patient.pk}&doctor={doctor.pk}&date={self.day}").json()
        return next(s for s in r["slots"] if s["state"] == "open")

    def test_search_finds_only_this_clinics_patients(self):
        names = lambda q, who=None: [p["name"] for p in self.staff(who).get(f"/api/staff/patients/?q={q}").json()["patients"]]
        self.assertEqual(names("amin"), ["Amina"])
        self.assertEqual(names("0722000001"), ["Amina"])
        self.assertEqual(names("rita"), [])
        self.assertEqual(names("rita", self.recep_b), ["Rita"])

    def test_staff_book_for_a_patient_and_system_picks_visit_length(self):
        s = self.open_slot(self.amina, self.ann)
        r = post(self.staff(), "/api/staff/book/", {"patient": self.amina.pk, "doctor": self.ann.pk, "start": s["start"], "type": "first"})
        self.assertEqual(r.status_code, 201)
        a = Appointment.objects.get(pk=r.json()["id"])
        self.assertEqual(a.kind, "follow_up")
        self.assertIn("You're booked", mail.outbox[-1].body)
        self.assertEqual(post(self.staff(), "/api/staff/book/", {"patient": self.brian.pk, "doctor": self.ann.pk, "start": s["start"]}).status_code, 409)

    def test_staff_cannot_touch_another_clinics_patients_doctors_or_visits(self):
        other = self.appt(self.ruth, self.rita)
        c = self.staff()
        self.assertEqual(post(c, "/api/staff/book/", {"patient": self.rita.pk, "doctor": self.ann.pk, "start": at_(self.day)}).status_code, 404)
        self.assertEqual(post(c, "/api/staff/book/", {"patient": self.brian.pk, "doctor": self.ruth.pk, "start": at_(self.day)}).status_code, 404)
        self.assertEqual(post(c, "/api/staff/checkin/", {"id": other.pk}).status_code, 404)
        self.assertEqual(post(c, "/api/staff/cancel/", {"id": other.pk, "reason": "clinic"}).status_code, 404)
        self.assertEqual(c.get(f"/api/staff/board/?date={self.day}").json()["visits"], [])

    def test_checkin_and_board(self):
        a = self.appt(self.ann, self.brian)
        c = self.staff()
        self.assertEqual(post(c, "/api/staff/checkin/", {"id": a.pk}).status_code, 200)
        self.assertEqual(post(c, "/api/staff/checkin/", {"id": a.pk}).status_code, 409)
        row = c.get(f"/api/staff/board/?date={self.day}").json()["visits"][0]
        self.assertEqual((row["patient"], row["doctor"], row["status"]), ("Brian", "Dr. Ann", "checked_in"))

    def test_staff_can_cancel_inside_twelve_hours_with_a_reason(self):
        soon = datetime.now(TZ) + timedelta(hours=3)
        a = Appointment.objects.create(clinic=self.A, doctor=self.ann, patient=self.brian, kind="first", starts_at=soon, ends_at=soon + timedelta(hours=1))
        c = self.staff()
        self.assertEqual(post(c, "/api/staff/cancel/", {"id": a.pk, "reason": "nonsense"}).status_code, 400)
        self.assertEqual(post(c, "/api/staff/cancel/", {"id": a.pk, "reason": "patient_request"}).status_code, 200)
        a.refresh_from_db()
        self.assertEqual((a.status, a.cancel_reason), ("cancelled", "Patient asked to cancel"))
        self.assertIn("cancelled", mail.outbox[-1].body)

    def test_front_desk_never_sees_clinical_content(self):
        a = self.appt(self.ann, self.amina, 9, 0, "follow_up")
        dc = client_for(self.ann.user)
        post(dc, "/api/doctor/action/", {"id": a.pk, "action": "start"})
        post(dc, "/api/doctor/save/", {"id": a.pk, "fields": {"plan": "Secret-plan-555"}, "meds": [{"name": "Secret-drug-666"}]})
        post(dc, "/api/doctor/action/", {"id": a.pk, "action": "sign"})
        self.amina.allergies = "Secret-allergy-777"
        self.amina.save()
        c = self.staff()
        blob = " ".join([c.get(f"/api/staff/board/?date={self.day}").content.decode(), c.get("/api/staff/patients/?q=amina").content.decode(),
                         c.get(f"/api/staff/day/?patient={self.amina.pk}&doctor={self.ann.pk}&date={self.day}").content.decode()])
        for secret in ("Secret-plan-555", "Secret-drug-666", "Secret-allergy-777"):
            self.assertNotIn(secret, blob)

    def test_staff_cannot_use_clinical_or_patient_screens(self):
        a = self.appt(self.ann, self.brian)
        c = self.staff()
        self.assertEqual(c.get(f"/api/doctor/appt/?id={a.pk}").status_code, 403)
        self.assertEqual(c.get("/api/doctors/").status_code, 403)
        self.assertEqual(client_for(self.amina.user).get("/api/staff/me/").status_code, 403)
        self.assertEqual(client_for(self.ann.user).get("/api/staff/board/?date=2030-01-02").status_code, 403)

    def test_staff_actions_are_audited(self):
        s = self.open_slot(self.amina, self.ann)
        post(self.staff(), "/api/staff/book/", {"patient": self.amina.pk, "doctor": self.ann.pk, "start": s["start"]})
        post(self.staff(), "/api/staff/register/", {"name": "Zed Zed", "phone": "0733 999 888", "consent": True})
        actions = set(AuditLog.objects.values_list("action", flat=True))
        self.assertTrue({"appointment_booked_by_staff", "patient_registered"} <= actions)


class ClinicAdmin(WorldTest):
    def test_only_the_clinic_admin_manages_team_and_sees_reports(self):
        for who in (self.recep, self.ann.user, self.amina.user):
            c = client_for(who)
            self.assertEqual(c.get("/api/staff/reports/").status_code, 403)
            self.assertEqual(c.get("/api/staff/team/").status_code, 403)
            self.assertEqual(post(c, "/api/staff/team/add/", {"role": "doctor", "name": "X", "email": "x@t.test", "phone": "0700 000 111"}).status_code, 403)

    def test_admin_adds_a_doctor_who_can_then_activate(self):
        r = post(client_for(self.cadmin), "/api/staff/team/add/", {"role": "doctor", "name": "Dr. New", "email": "new@t.test", "phone": "0755 000 111", "specialty": "ENT"})
        self.assertEqual(r.status_code, 201)
        d = Doctor.objects.get(name="Dr. New")
        self.assertEqual((d.clinic_id, d.user.role, d.specialty), (self.A.pk, "doctor", "ENT"))
        self.assertIn("/activate/", mail.outbox[-1].body)
        self.assertEqual(post(client_for(self.cadmin), "/api/staff/team/add/", {"role": "clinic_admin", "name": "X", "email": "y@t.test", "phone": "0700 000 222"}).status_code, 400)
        self.assertEqual(post(client_for(self.cadmin), "/api/staff/team/add/", {"role": "doctor", "name": "NoMail", "phone": "0700 000 333"}).status_code, 400)

    def test_reports_count_this_clinics_visits_only(self):
        past = datetime.now(TZ) - timedelta(days=5)
        def mk(doc, pat, status, reason=""):
            Appointment.objects.create(clinic=doc.clinic, doctor=doc, patient=pat, kind="follow_up", status=status, cancel_reason=reason,
                                       starts_at=past + timedelta(minutes=len(Appointment.objects.all()) * 50), ends_at=past + timedelta(minutes=len(Appointment.objects.all()) * 50 + 45))
        mk(self.ben, self.brian, "completed"); mk(self.ben, self.brian, "completed"); mk(self.ben, self.amina, "no_show")
        mk(self.ben, self.amina, "cancelled", "Cancelled by patient"); mk(self.ruth, self.rita, "completed")
        r = client_for(self.cadmin).get("/api/staff/reports/").json()
        self.assertEqual((r["completed"], r["no_show"], r["cancelled"]), (2, 1, 1))          # Ruth's visit (other clinic) and the 30-day-old visit are not counted
        self.assertEqual(r["cancel_reasons"], {"Cancelled by patient": 1})
        self.assertNotIn("Dr. Ruth", [x["doctor"] for x in r["by_doctor"]])
        self.assertEqual(r["no_show_rate"], round(100 * 1 / 3))


def at_(day):
    from .helpers import at
    return at(day, 10).isoformat()
