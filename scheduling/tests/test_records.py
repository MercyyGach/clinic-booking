from datetime import timedelta

from django.utils import timezone

from scheduling.models import AuditLog, Patient
from .helpers import WorldTest, client_for, post


class MyPatients(WorldTest):
    """A doctor can list, search and open every one of their own patients, and nobody else's."""

    def setUp(self):
        super().setUp()
        self.appt(self.ann, self.brian, 9)                                   # Brian: booked, never seen
        self.appt(self.ben, self.amina, 11)                                   # Amina also sees Ben
        self.c = client_for(self.ann.user)

    def names(self, qs=""):
        return [p["name"] for p in self.c.get("/api/doctor/patients/" + qs).json()["patients"]]

    def test_lists_only_my_patients_not_just_today(self):
        self.assertEqual(sorted(self.names()), ["Amina", "Brian"])
        self.assertEqual(self.names("?q=bri"), ["Brian"])
        self.assertEqual(self.names("?q=%2B254722000001"), ["Amina"])        # by phone
        self.assertNotIn("Rita", self.names())                               # other clinic

    def test_filters(self):
        self.assertEqual(self.names("?show=new"), ["Brian"])
        self.assertEqual(self.names("?show=returning"), ["Amina"])
        self.assertEqual(self.names("?seen=never"), ["Brian"])
        self.assertEqual(self.names("?seen=90"), ["Amina"])                  # last seen 30 days ago
        self.assertEqual(self.names("?seen=older"), [])
        self.assertEqual(self.names("?seen=30"), [])
        self.assertEqual(self.names("?status=left"), [])
        self.assertEqual(self.names("?sort=recent")[0], "Amina")
        body = self.c.get("/api/doctor/patients/?limit=1").json()
        self.assertEqual((body["total"], body["has_more"], len(body["patients"])), (2, True, 1))

    def test_a_cancelled_only_patient_is_not_mine(self):
        self.appt(self.ann, self.patient("zed", "Zed", self.A, "zed@t.test", "+254722000009"), 15, status="cancelled")
        self.assertNotIn("Zed", self.names())

    def test_full_history_and_audit(self):
        p = self.c.get(f"/api/doctor/patient/?id={self.amina.pk}").json()
        self.assertEqual(p["patient"]["name"], "Amina")
        self.assertEqual(p["stats"]["visits"], 1)
        self.assertEqual(p["history"][0]["fields"], [{"key": "plan", "label": "Assessment and plan", "value": "Old plan"}])
        self.assertEqual(len(p["upcoming"]), 0)    # her booking is with Ben, so not visible to Ann
        self.assertTrue(AuditLog.objects.filter(action="patient_record_viewed", resource=f"patient:{self.amina.pk}").exists())

    def test_other_doctors_and_clinics_get_404(self):
        self.assertEqual(self.c.get(f"/api/doctor/patient/?id={self.rita.pk}").status_code, 404)
        ben = client_for(self.ben.user)
        self.assertEqual(ben.get(f"/api/doctor/patient/?id={self.brian.pk}").status_code, 404)   # Brian is only Ann's
        self.assertEqual(self.c.get("/api/doctor/patient/?id=abc").status_code, 404)

    def test_receptionist_and_patient_are_refused(self):
        for u in (self.recep, self.amina.user):
            c = client_for(u)
            for url in ("/api/doctor/patients/", f"/api/doctor/patient/?id={self.amina.pk}", "/api/doctor/report.pdf"):
                self.assertEqual(c.get(url).status_code, 403)


class Reports(WorldTest):
    def setUp(self):
        super().setUp()
        self.appt(self.ann, self.brian, 9)
        self.c = client_for(self.ann.user)

    def test_one_patient_pdf(self):
        r = self.c.get(f"/api/doctor/report.pdf?patient={self.amina.pk}")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/pdf"))
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertIn("amina", r["Content-Disposition"])
        self.assertIn("no-store", r["Cache-Control"])
        self.assertTrue(AuditLog.objects.filter(action="report_downloaded", resource=f"patient:{self.amina.pk}").exists())

    def test_all_patients_pdf_both_levels_of_detail(self):
        for q in ("?patient=all&detail=summary", "?patient=all&detail=full", ""):
            r = self.c.get("/api/doctor/report.pdf" + q)
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertTrue(AuditLog.objects.filter(action="report_downloaded", resource="patients:all").exists())

    def test_cannot_export_someone_elses_patient(self):
        self.assertEqual(self.c.get(f"/api/doctor/report.pdf?patient={self.rita.pk}").status_code, 404)
        self.assertEqual(client_for(self.ben.user).get(f"/api/doctor/report.pdf?patient={self.brian.pk}").status_code, 404)


class Dashboards(WorldTest):
    def cards(self, u):
        r = client_for(u).get("/api/dashboard/")
        self.assertEqual(r.status_code, 200)
        return {c["key"]: c["value"] for c in r.json()["cards"]}

    def test_every_role_gets_cards(self):
        self.appt(self.ann, self.brian, 9, day=timezone.now().astimezone(__import__("scheduling.engine", fromlist=["TZ"]).TZ).date())
        self.assertIn("today", self.cards(self.ann.user))
        self.assertEqual(self.cards(self.ann.user)["patients"], 2)
        self.assertIn("next", self.cards(self.amina.user))
        self.assertEqual(self.cards(self.amina.user)["done"], 1)
        self.assertIn("today", self.cards(self.recep))
        self.assertIn("rate", self.cards(self.cadmin))
        self.assertNotIn("rate", self.cards(self.recep))        # reports are for the clinic admin only
        su = client_for(self.make_superadmin()).get("/api/dashboard/").json()
        self.assertEqual(su["cards"][0]["value"], 2)
        self.assertEqual({c["name"] for c in su["clinics"]}, {"A", "B"})

    def make_superadmin(self):
        from scheduling.models import User
        return User.objects.create_superuser("root", "root@t.test", "pw-Test-12345!")

    def test_signed_out_is_refused(self):
        from django.test import Client
        self.assertEqual(Client().get("/api/dashboard/").status_code, 401)

    def test_dashboards_never_contain_notes(self):
        import json
        for u in (self.recep, self.cadmin):
            self.assertNotIn("Old plan", json.dumps(client_for(u).get("/api/dashboard/").json()))

    def test_doctor_home_is_one_call(self):
        j = client_for(self.ann.user).get("/api/doctor/home/").json()
        self.assertEqual(set(j), {"me", "day", "appointments", "offers", "cards"})
        self.assertEqual(j["me"]["clinic"], "A")


class Branding(WorldTest):
    def test_favicon(self):
        from django.test import Client
        for path in ("/favicon.svg", "/favicon.ico"):
            r = Client().get(path)
            self.assertEqual((r.status_code, r["Content-Type"]), (200, "image/svg+xml"))

    def test_pages_say_clinique_and_name_the_clinic(self):
        for u, path in ((self.ann.user, "/doctor/"), (self.recep, "/staff/"), (self.amina.user, "/")):
            html = client_for(u).get(path).content.decode()
            self.assertIn("Clinique", html)
            self.assertIn('rel="icon"', html)
            self.assertIn(">A<", html)               # the clinic's own name, after the dash
        from django.test import Client
        login = Client().get("/login/").content.decode()
        self.assertIn("Clinique", login)
        self.assertNotIn("Lakeview", login)
