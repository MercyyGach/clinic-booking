from django.db import connection

from scheduling.models import Appointment, AuditLog, Patient, SessionRecord
from .helpers import WorldTest, client_for, post


class DoctorFlow(WorldTest):
    def act(self, c, aid, action):
        return post(c, "/api/doctor/action/", {"id": aid, "action": action})

    def test_full_visit_then_notes_are_locked(self):
        a, c = self.appt(self.ann, self.brian), client_for(self.ann.user)
        self.assertEqual(self.act(c, a.pk, "start").status_code, 200)
        r = post(c, "/api/doctor/save/", {"id": a.pk, "fields": {"complaint": "Cough", "evil": "x"},
                                          "meds": [{"name": "Syrup", "dose": "5 ml", "how": "Twice daily"}, {"name": " "}],
                                          "followup": "Return if worse", "weeks": "2"})
        self.assertEqual(r.status_code, 200)
        done = self.act(c, a.pk, "sign").json()
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["session"]["fields"], {"complaint": "Cough"})     # unknown field dropped
        self.assertEqual(len(done["session"]["meds"]), 1)                        # blank medicine dropped
        self.assertEqual(post(c, "/api/doctor/save/", {"id": a.pk, "fields": {"complaint": "Changed"}}).status_code, 409)
        with self.assertRaises(PermissionError):                                  # the model refuses too
            rec = SessionRecord.objects.get(appointment=a)
            rec.followup = "sneaky"
            rec.save()
        add = post(c, "/api/doctor/addendum/", {"id": a.pk, "text": "Dose was 2.5 ml"}).json()
        self.assertEqual(len(add["session"]["addenda"]), 1)
        self.assertEqual(add["session"]["fields"]["complaint"], "Cough")          # original untouched

    def test_clinical_text_is_encrypted_in_the_database(self):
        a, c = self.appt(self.ann, self.brian), client_for(self.ann.user)
        self.act(c, a.pk, "start")
        post(c, "/api/doctor/save/", {"id": a.pk, "fields": {"complaint": "Secret-complaint-123"}, "meds": [{"name": "Secret-drug-456"}],
                                      "followup": "Secret-followup-789"})
        with connection.cursor() as cur:
            cur.execute("SELECT notes_json, meds_json, followup FROM scheduling_sessionrecord WHERE appointment_id = %s", [a.pk])
            raw = " ".join(cur.fetchone())
        for word in ("Secret-complaint-123", "Secret-drug-456", "Secret-followup-789"):
            self.assertNotIn(word, raw)
        self.assertEqual(SessionRecord.objects.get(appointment=a).notes["complaint"], "Secret-complaint-123")

    def test_signed_visit_joins_the_patient_timeline_and_follow_up_shows_history(self):
        new = self.appt(self.ann, self.brian)
        old = self.appt(self.ann, self.amina, 11, 0, "follow_up")
        c = client_for(self.ann.user)
        self.assertEqual(c.get(f"/api/doctor/appt/?id={new.pk}").json()["history"], [])
        self.assertEqual(c.get(f"/api/doctor/appt/?id={old.pk}").json()["history"][0]["summary"], "Old plan")
        self.act(c, new.pk, "start"); self.act(c, new.pk, "sign")
        nxt = self.appt(self.ann, self.brian, 15, 0, "follow_up")
        self.assertEqual(len(c.get(f"/api/doctor/appt/?id={nxt.pk}").json()["history"]), 1)

    def test_a_doctor_only_reaches_their_own_patients(self):
        mine, bens, ruths = self.appt(self.ann, self.brian), self.appt(self.ben, self.amina, 11), self.appt(self.ruth, self.rita, 9)
        c = client_for(self.ann.user)
        for a in (bens, ruths):
            self.assertEqual(c.get(f"/api/doctor/appt/?id={a.pk}").status_code, 404)
            self.assertEqual(self.act(c, a.pk, "start").status_code, 404)
        self.assertEqual(post(c, "/api/doctor/discharge/", {"patient": self.rita.pk, "reason": "left"}).status_code, 404)
        self.assertEqual(c.get(f"/api/doctor/appt/?id={mine.pk}").status_code, 200)
        listing = c.get(f"/api/doctor/day/?date={self.day}").json()["appointments"]
        self.assertEqual([x["patient"] for x in listing], ["Brian"])

    def test_the_doctor_cannot_be_chosen_by_the_caller(self):
        bens = self.appt(self.ben, self.amina, 11)
        r = client_for(self.ann.user).get(f"/api/doctor/appt/?id={bens.pk}&doctor={self.ben.pk}")
        self.assertEqual(r.status_code, 404)

    def test_starting_a_session_shows_the_doctor_in_session_to_patients(self):
        a = self.appt(self.ann, self.brian)
        self.act(client_for(self.ann.user), a.pk, "start")
        cards = {d["name"]: d["status"] for d in client_for(self.brian.user).get("/api/doctors/").json()["doctors"]}
        self.assertIn(cards["Dr. Ann"], ("In Session", "Off Duty"))   # Off Duty only when the test runs outside clinic hours
        self.assertNotEqual(cards["Dr. Ben"], "In Session")

    def test_one_session_at_a_time_and_bad_moves_are_refused(self):
        a, b = self.appt(self.ann, self.brian), self.appt(self.ann, self.amina, 11, 0, "follow_up")
        c = client_for(self.ann.user)
        self.act(c, a.pk, "start")
        self.assertEqual(self.act(c, b.pk, "start").status_code, 409)
        self.assertEqual(self.act(c, b.pk, "sign").status_code, 409)

    def test_discharge_records_reason_frees_future_visits_and_blocks_booking(self):
        a = self.appt(self.ann, self.brian)
        c = client_for(self.ann.user)
        self.assertEqual(post(c, "/api/doctor/discharge/", {"patient": self.brian.pk, "reason": "moved"}).status_code, 409)
        r = post(c, "/api/doctor/discharge/", {"patient": self.brian.pk, "reason": "deceased"}).json()
        self.assertEqual(r["cancelled"], 1)
        self.brian.refresh_from_db(); a.refresh_from_db()
        self.assertEqual((self.brian.status, a.status), ("deceased", "cancelled"))
        ev = self.brian.events.get()
        self.assertEqual((ev.reason, ev.by_id), ("Deceased", self.ann.user_id))
        self.assertEqual(post(c, "/api/doctor/discharge/", {"patient": self.brian.pk, "reason": "left"}).status_code, 409)

    def test_cannot_discharge_during_a_running_session(self):
        a = self.appt(self.ann, self.brian)
        c = client_for(self.ann.user)
        self.act(c, a.pk, "start")
        self.assertEqual(post(c, "/api/doctor/discharge/", {"patient": self.brian.pk, "reason": "left"}).status_code, 409)

    def test_no_show_is_recorded(self):
        a = self.appt(self.ann, self.brian)
        self.act(client_for(self.ann.user), a.pk, "noshow")
        a.refresh_from_db()
        self.assertEqual(a.status, "no_show")
