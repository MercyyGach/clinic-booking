from django.db import IntegrityError, connection, transaction
from django.test import skipUnlessDBFeature
from unittest import skipUnless

from scheduling.models import Appointment
from .helpers import WorldTest, at, client_for, post


class Booking(WorldTest):
    def open_slot(self, who, doctor, h_min="08:00"):
        r = client_for(who.user).get(f"/api/day/?doctor={doctor.pk}&date={self.day}").json()
        return next(s for s in r["slots"] if s["state"] == "open" and s["start"][11:16] >= h_min)

    def book(self, who, doctor, slot, **extra):
        return post(client_for(who.user), "/api/book/", {"doctor": doctor.pk, "start": slot["start"], **extra})

    def test_system_decides_visit_length_not_the_patient(self):
        s_new = self.open_slot(self.brian, self.ann)
        r = self.book(self.brian, self.ann, s_new, type="follow_up")        # tries to pick the shorter visit
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Appointment.objects.get(pk=r.json()["id"]).kind, "first")
        s_old = self.open_slot(self.amina, self.ann, "11:00")
        r2 = self.book(self.amina, self.ann, s_old, type="first")
        a = Appointment.objects.get(pk=r2.json()["id"])
        self.assertEqual((a.kind, (a.ends_at - a.starts_at).seconds // 60), ("follow_up", 45))

    def test_nobody_can_double_book_or_overlap(self):
        s = self.open_slot(self.brian, self.ann)
        self.assertEqual(self.book(self.brian, self.ann, s).status_code, 201)
        self.assertEqual(self.book(self.amina, self.ann, s).status_code, 409)
        from datetime import datetime, timedelta
        later = {"start": (datetime.fromisoformat(s["start"]) + timedelta(minutes=15)).isoformat()}
        self.assertEqual(self.book(self.amina, self.ann, later).status_code, 409)

    def test_cancelled_time_opens_again(self):
        s = self.open_slot(self.brian, self.ann)
        aid = self.book(self.brian, self.ann, s).json()["id"]
        self.assertEqual(post(client_for(self.brian.user), "/api/cancel/", {"id": aid}).status_code, 200)
        self.assertEqual(self.book(self.amina, self.ann, s).status_code, 201)

    def test_cancelling_inside_twelve_hours_is_refused(self):
        from datetime import datetime, timedelta
        from scheduling.engine import TZ
        soon = datetime.now(TZ) + timedelta(hours=5)
        a = Appointment.objects.create(clinic=self.A, doctor=self.ann, patient=self.brian, kind="first", starts_at=soon, ends_at=soon + timedelta(hours=1))
        r = post(client_for(self.brian.user), "/api/cancel/", {"id": a.pk})
        self.assertEqual(r.status_code, 409)
        self.assertIn("12 hours", r.json()["error"])

    def test_cannot_cancel_someone_elses_booking(self):
        a = self.appt(self.ann, self.brian)
        self.assertEqual(post(client_for(self.amina.user), "/api/cancel/", {"id": a.pk}).status_code, 404)
        a.refresh_from_db()
        self.assertEqual(a.status, "booked")

    def test_other_clinics_doctors_are_invisible_and_unbookable(self):
        c = client_for(self.brian.user)
        self.assertNotIn("Dr. Ruth", [d["name"] for d in c.get("/api/doctors/").json()["doctors"]])
        self.assertEqual(c.get(f"/api/day/?doctor={self.ruth.pk}&date={self.day}").status_code, 404)
        self.assertEqual(post(c, "/api/book/", {"doctor": self.ruth.pk, "start": at(self.day, 10).isoformat()}).status_code, 404)

    def test_discharged_patients_cannot_book(self):
        self.brian.status = "left"
        self.brian.save()
        self.assertEqual(post(client_for(self.brian.user), "/api/book/", {"doctor": self.ann.pk, "start": at(self.day, 10).isoformat()}).status_code, 409)

    def test_my_bookings_shows_only_my_own(self):
        self.appt(self.ann, self.brian, 9)
        self.assertEqual(client_for(self.amina.user).get("/api/mine/").json()["bookings"], [])
        self.assertEqual(len(client_for(self.brian.user).get("/api/mine/").json()["bookings"]), 1)

    def test_availability_never_contains_patient_names(self):
        self.appt(self.ann, self.brian, 9)
        text = client_for(self.amina.user).get(f"/api/day/?doctor={self.ann.pk}&date={self.day}").content.decode()
        self.assertNotIn("Brian", text)

    def test_lunch_and_weekend(self):
        r = client_for(self.brian.user).get(f"/api/day/?doctor={self.ann.pk}&date={self.day}").json()
        self.assertNotIn("13:00", [s["start"][11:16] for s in r["slots"]])
        from datetime import timedelta
        sat = self.day + timedelta(days=(5 - self.day.weekday()) % 7 or 7)
        self.assertTrue(client_for(self.brian.user).get(f"/api/day/?doctor={self.ann.pk}&date={sat}").json()["closed"])


@skipUnless(connection.vendor == "postgresql", "the database-level overlap rule only exists on PostgreSQL")
class DatabaseRefusesOverlaps(WorldTest):
    def test_overlap_is_refused_by_postgresql_itself(self):
        self.appt(self.ann, self.brian, 9)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.appt(self.ann, self.amina, 9, 15, "follow_up")
        self.appt(self.ann, self.amina, 10, 0, "follow_up")        # back-to-back is fine
        self.appt(self.ben, self.amina, 9, 0)                       # another doctor is fine
        self.appt(self.ann, self.amina, 9, 0, status="cancelled")   # cancelled visits don't block
