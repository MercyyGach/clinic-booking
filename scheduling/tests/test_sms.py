import json
import urllib.parse
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from scheduling import notify, sms
from scheduling.engine import TZ
from scheduling.models import Appointment, Reminder
from .helpers import WorldTest, client_for, post

SANDBOX = dict(AT_USERNAME="sandbox", AT_API_KEY="sandbox-key", AT_SENDER_ID="")
LIVE = dict(AT_USERNAME="clinicapp", AT_API_KEY="live-key", AT_SENDER_ID="CLINIC")


def fake_response(code=101, status="Sent"):
    body = json.dumps({"SMSMessageData": {"Message": "x", "Recipients": [{"number": "+254700000000", "statusCode": code, "status": status}]}}).encode()
    resp = mock.MagicMock()
    resp.__enter__.return_value.read.return_value = body
    return resp


class Client(SimpleTestCase):
    def sent(self, patched):
        req = patched.call_args[0][0]
        return req.full_url, dict(req.header_items()), urllib.parse.parse_qs(req.data.decode())

    @override_settings(AT_USERNAME="", AT_API_KEY="")
    def test_not_configured_does_nothing(self):
        self.assertEqual(sms.send("+254700000000", "hi"), (False, "SMS not configured"))

    @override_settings(**SANDBOX)
    def test_sandbox_uses_the_legacy_endpoint_without_a_sender_id(self):
        with mock.patch("urllib.request.urlopen", return_value=fake_response()) as m:
            self.assertEqual(sms.send("+254700000000", "hello"), (True, "Sent"))
        url, headers, form = self.sent(m)
        self.assertEqual(url, sms.LEGACY_URL)
        self.assertEqual(headers["Apikey"], "sandbox-key")                      # the key travels in a header, not the body
        self.assertEqual((form["username"], form["to"], form["message"]), (["sandbox"], ["+254700000000"], ["hello"]))
        self.assertNotIn("from", form)
        self.assertNotIn("sandbox-key", json.dumps(form))

    @override_settings(**LIVE)
    def test_live_with_a_sender_id_uses_the_bulk_endpoint(self):
        with mock.patch("urllib.request.urlopen", return_value=fake_response()) as m:
            sms.send("+254700000000", "hello")
        url, _, form = self.sent(m)
        self.assertEqual(url, sms.BULK_URL)
        self.assertEqual((form["phoneNumber"], form["senderId"]), (["+254700000000"], ["CLINIC"]))

    @override_settings(**LIVE)
    def test_refusals_and_network_failures_never_raise(self):
        with mock.patch("urllib.request.urlopen", return_value=fake_response(403, "InvalidPhoneNumber")):
            self.assertEqual(sms.send("12", "x"), (False, "InvalidPhoneNumber"))
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            self.assertEqual(sms.send("+254700000000", "x"), (False, "OSError"))
        with mock.patch("urllib.request.urlopen", return_value=mock.MagicMock(**{"__enter__.return_value.read.return_value": b"not json"})):
            self.assertFalse(sms.send("+254700000000", "x")[0])


class Routing(WorldTest):
    @override_settings(**SANDBOX)
    def test_codes_stay_off_sms_when_there_is_an_email(self):
        with mock.patch("scheduling.sms.send", return_value=(True, "Sent")) as m:
            self.assertEqual(notify.send(self.amina.user, "Code", "123456", sms_only_if_no_email=True), "email")
        m.assert_not_called()

    @override_settings(**SANDBOX)
    def test_ordinary_messages_go_by_email_and_sms(self):
        with mock.patch("scheduling.sms.send", return_value=(True, "Sent")) as m:
            self.assertEqual(notify.send(self.amina.user, "Booked", "You're booked"), "email")
        m.assert_called_once_with("+254722000001", "You're booked")

    @override_settings(**SANDBOX)
    def test_no_email_falls_back_to_sms_and_reports_failure_honestly(self):
        self.amina.user.email = None
        with mock.patch("scheduling.sms.send", return_value=(True, "Sent")):
            self.assertEqual(notify.send(self.amina.user, "Code", "1", sms_only_if_no_email=True), "sms")
        with mock.patch("scheduling.sms.send", return_value=(False, "InvalidSenderId")):
            self.assertEqual(notify.send(self.amina.user, "Code", "1", sms_only_if_no_email=True), "sms_pending")

    @override_settings(**SANDBOX)
    def test_a_broken_sms_service_never_blocks_a_booking(self):
        s = client_for(self.recep).get(f"/api/staff/day/?patient={self.amina.pk}&doctor={self.ann.pk}&date={self.day}").json()["slots"][0]
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            r = post(client_for(self.recep), "/api/staff/book/", {"patient": self.amina.pk, "doctor": self.ann.pk, "start": s["start"]})
        self.assertEqual(r.status_code, 201)


@override_settings(**SANDBOX)
class Reminders(WorldTest):
    def run_cmd(self):
        out = StringIO()
        with mock.patch("scheduling.sms.send", return_value=(True, "Sent")) as m:
            call_command("send_reminders", stdout=out)
        return int(out.getvalue().split(":")[1]), m

    def visit(self, hours, booked_hours_ago=72, status="booked", patient=None):
        start = timezone.now() + timedelta(hours=hours)
        a = Appointment.objects.create(clinic=self.A, doctor=self.ann, patient=patient or self.brian, kind="first", status=status,
                                       starts_at=start, ends_at=start + timedelta(hours=1))
        Appointment.objects.filter(pk=a.pk).update(created_at=timezone.now() - timedelta(hours=booked_hours_ago))
        return a

    def test_day_before_reminder_goes_by_email_and_sms_once(self):
        a = self.visit(20)
        n, sms_mock = self.run_cmd()
        self.assertEqual(n, 1)
        same_day = a.starts_at.astimezone(TZ).date() == timezone.now().astimezone(TZ).date()
        self.assertIn("today" if same_day else "tomorrow", mail.outbox[-1].body)
        self.assertIn("Dr. Ann", mail.outbox[-1].body)
        sms_mock.assert_called_once()
        self.assertEqual(self.run_cmd()[0], 0)                                 # running again sends nothing

    def test_two_hour_reminder_follows_the_day_before_one(self):
        a = self.visit(20)
        self.run_cmd()
        Appointment.objects.filter(pk=a.pk).update(starts_at=timezone.now() + timedelta(hours=1, minutes=30), ends_at=timezone.now() + timedelta(hours=2, minutes=30))
        n, _ = self.run_cmd()
        self.assertEqual((n, sorted(Reminder.objects.values_list("kind", flat=True))), (1, ["day_before", "two_hours"]))
        self.assertIn("today", mail.outbox[-1].body)

    def test_not_sent_when_too_early_cancelled_discharged_or_just_booked(self):
        self.visit(30)                                                          # more than 24 h away
        self.visit(10, status="cancelled")
        self.visit(10, status="no_show")
        gone = self.visit(10, patient=self.amina)
        self.amina.status = "left"
        self.amina.save()
        self.visit(14, booked_hours_ago=0)                                      # booked a moment ago: they were just told
        self.assertEqual(self.run_cmd()[0], 0)

    def test_a_visit_booked_the_same_day_only_gets_the_two_hour_reminder(self):
        a = self.visit(5, booked_hours_ago=3)                                   # booked 3 h ago for 5 h from now
        self.assertEqual(self.run_cmd()[0], 0)                                  # not yet within 2 hours, and no "day before" needed
        Appointment.objects.filter(pk=a.pk).update(starts_at=timezone.now() + timedelta(hours=1), ends_at=timezone.now() + timedelta(hours=2))
        self.assertEqual(self.run_cmd()[0], 1)
        self.assertEqual(list(Reminder.objects.values_list("kind", flat=True)), ["two_hours"])


class TestCommand(SimpleTestCase):
    @override_settings(AT_USERNAME="", AT_API_KEY="")
    def test_refuses_politely_when_not_configured(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command("sms_test", "0712345678")

    @override_settings(**SANDBOX)
    def test_reports_acceptance(self):
        out = StringIO()
        with mock.patch("urllib.request.urlopen", return_value=fake_response()):
            call_command("sms_test", "0712 345 678", stdout=out)
        self.assertIn("Accepted", out.getvalue())
