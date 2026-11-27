from datetime import timedelta

from django.core import mail
from django.utils import timezone

from scheduling import waitlist
from scheduling.models import Appointment, SlotOffer, Waitlist
from .helpers import WorldTest, client_for, post


class WaitlistFlow(WorldTest):
    def setUp(self):
        super().setUp()
        self.booked = self.appt(self.ann, self.brian, 9, 0)            # Brian holds 09:00-10:00 (first visit)

    def join(self, patient, doctor=None, day=None):
        return post(client_for(patient.user), "/api/waitlist/join/", {"doctor": (doctor or self.ann).pk, "date": str(day or self.day)})

    def brian_cancels(self):
        return post(client_for(self.brian.user), "/api/cancel/", {"id": self.booked.pk})

    def open_starts(self, patient):
        r = client_for(patient.user).get(f"/api/day/?doctor={self.ann.pk}&date={self.day}").json()
        return [s["start"][11:16] for s in r["slots"] if s["state"] == "open"]

    def test_joining_and_leaving(self):
        self.assertEqual(self.join(self.amina).status_code, 201)
        self.assertEqual(self.join(self.amina).status_code, 201)              # joining twice doesn't duplicate
        self.assertEqual(Waitlist.objects.filter(patient=self.amina, active=True).count(), 1)
        c = client_for(self.amina.user)
        wid = c.get("/api/waitlist/").json()["entries"][0]["id"]
        self.assertEqual(post(c, "/api/waitlist/leave/", {"id": wid}).status_code, 200)
        self.assertEqual(c.get("/api/waitlist/").json()["entries"], [])
        self.assertEqual(self.join(self.amina, day=self.day - timedelta(days=30)).status_code, 400)

    def test_cancel_holds_the_time_for_the_doctors_decision(self):
        self.join(self.amina)
        self.assertNotIn("09:00", self.open_starts(self.amina))               # Brian still holds it
        self.brian_cancels()
        o = SlotOffer.objects.get()
        self.assertEqual((o.status, o.patient_id, o.doctor_id), ("awaiting_doctor", self.amina.pk, self.ann.pk))
        self.assertNotIn("09:00", self.open_starts(self.brian))               # nobody else can grab it meanwhile
        pending = client_for(self.ann.user).get("/api/doctor/offers/").json()["offers"]
        self.assertEqual([p["patient"] for p in pending], ["Amina"])

    def test_doctor_offers_patient_accepts_and_is_booked(self):
        self.join(self.amina)
        self.brian_cancels()
        o = SlotOffer.objects.get()
        mail.outbox.clear()
        self.assertEqual(post(client_for(self.ann.user), "/api/doctor/offers/decide/", {"id": o.pk, "choice": "offer"}).status_code, 200)
        self.assertIn("offered you", mail.outbox[-1].body)
        c = client_for(self.amina.user)
        offers = c.get("/api/waitlist/").json()["offers"]
        self.assertEqual(len(offers), 1)
        self.assertEqual(post(c, "/api/offers/respond/", {"id": offers[0]["id"], "accept": True}).json(), {"booked": True})
        a = Appointment.objects.get(patient=self.amina, status="booked")
        self.assertEqual((a.doctor_id, a.starts_at, a.kind, (a.ends_at - a.starts_at).seconds // 60), (self.ann.pk, self.booked.starts_at, "follow_up", 45))
        self.assertFalse(Waitlist.objects.get(patient=self.amina).active)
        self.assertEqual(post(c, "/api/offers/respond/", {"id": offers[0]["id"], "accept": True}).status_code, 409)

    def test_doctor_can_leave_the_time_open(self):
        self.join(self.amina)
        self.brian_cancels()
        o = SlotOffer.objects.get()
        post(client_for(self.ann.user), "/api/doctor/offers/decide/", {"id": o.pk, "choice": "leave"})
        self.assertIn("09:00", self.open_starts(self.brian))
        self.assertEqual(client_for(self.amina.user).get("/api/waitlist/").json()["offers"], [])

    def test_nobody_decides_in_time_so_the_time_returns_to_the_public(self):
        self.join(self.amina)
        self.brian_cancels()
        SlotOffer.objects.update(decide_by=timezone.now() - timedelta(seconds=1))
        self.assertIn("09:00", self.open_starts(self.brian))
        self.assertEqual(client_for(self.ann.user).get("/api/doctor/offers/").json()["offers"], [])

    def test_offer_expires_if_the_patient_is_too_slow(self):
        self.join(self.amina)
        self.brian_cancels()
        o = SlotOffer.objects.get()
        post(client_for(self.ann.user), "/api/doctor/offers/decide/", {"id": o.pk, "choice": "offer"})
        SlotOffer.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(post(client_for(self.amina.user), "/api/offers/respond/", {"id": o.pk, "accept": True}).status_code, 409)
        self.assertIn("09:00", self.open_starts(self.brian))

    def test_declining_frees_the_time(self):
        self.join(self.amina)
        self.brian_cancels()
        o = SlotOffer.objects.get()
        post(client_for(self.ann.user), "/api/doctor/offers/decide/", {"id": o.pk, "choice": "offer"})
        post(client_for(self.amina.user), "/api/offers/respond/", {"id": o.pk, "accept": False})
        self.assertEqual(SlotOffer.objects.get().status, "declined")
        self.assertIn("09:00", self.open_starts(self.brian))

    def test_people_can_only_touch_their_own_offers(self):
        self.join(self.amina)
        self.brian_cancels()
        o = SlotOffer.objects.get()
        self.assertEqual(post(client_for(self.ben.user), "/api/doctor/offers/decide/", {"id": o.pk, "choice": "offer"}).status_code, 404)   # another doctor
        post(client_for(self.ann.user), "/api/doctor/offers/decide/", {"id": o.pk, "choice": "offer"})
        self.assertEqual(post(client_for(self.brian.user), "/api/offers/respond/", {"id": o.pk, "accept": True}).status_code, 409)       # not their offer
        self.assertEqual(post(client_for(self.ann.user), "/api/doctor/offers/decide/", {"id": o.pk, "choice": "leave"}).status_code, 404)  # already decided

    def test_first_in_line_wins_and_visit_length_must_fit(self):
        carol = self.patient("carol", "Carol", self.A, "carol@t.test", "+254722000009")      # a new patient: needs 60 minutes
        short = self.appt(self.ann, self.brian, 11, 0, "follow_up")                           # a 45-minute slot gets freed
        self.join(carol)
        self.join(self.amina)                                                                  # Amina (45 min) joined second
        post(client_for(self.brian.user), "/api/cancel/", {"id": short.pk})
        self.assertEqual(SlotOffer.objects.get().patient_id, self.amina.pk)                   # Carol doesn't fit 45 minutes, so Amina is next
        SlotOffer.objects.all().delete()
        self.brian_cancels()                                                                   # a 60-minute slot: Carol was first in line
        self.assertEqual(SlotOffer.objects.get().patient_id, carol.pk)

    def test_staff_cancellation_also_opens_an_offer(self):
        self.join(self.amina)
        post(client_for(self.recep), "/api/staff/cancel/", {"id": self.booked.pk, "reason": "clinic"})
        self.assertEqual(SlotOffer.objects.get().status, "awaiting_doctor")

    def test_no_waitlist_means_the_time_just_returns_to_the_pool(self):
        self.brian_cancels()
        self.assertEqual(SlotOffer.objects.count(), 0)
        self.assertIn("09:00", self.open_starts(self.amina))
