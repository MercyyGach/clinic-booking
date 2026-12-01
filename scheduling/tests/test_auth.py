from datetime import timedelta

from django.conf import settings
from django.core import mail
from django.test import Client, SimpleTestCase
from django.utils import timezone

from scheduling.models import LoginCode
from .helpers import PW, WorldTest, client_for, post, sign_in


class SignIn(WorldTest):
    def test_each_kind_of_identifier_reaches_the_code_step(self):
        for ident in ("ann@t.test", "ANN@T.TEST", "ann", "+254711000001", "0711 000 001", "711000001"):
            r = post(Client(), "/api/auth/login/", {"identifier": ident, "password": PW})
            self.assertEqual((ident, r.status_code), (ident, 200))

    def test_password_then_code_then_signed_in(self):
        c = Client()
        self.assertEqual(c.get("/api/me/").status_code, 401)
        post(c, "/api/auth/login/", {"identifier": "ann", "password": PW})
        self.assertEqual(c.get("/api/me/").status_code, 401)            # password alone is not enough
        r = sign_in(Client(), "ann")
        self.assertEqual(r.json()["next"], "/doctor/")
        c2 = Client()
        sign_in(c2, "amina@t.test")
        self.assertEqual(c2.get("/api/me/").json()["role"], "patient")

    def test_wrong_password_and_unknown_account_look_identical(self):
        a = post(Client(), "/api/auth/login/", {"identifier": "ann", "password": "nope"})
        b = post(Client(), "/api/auth/login/", {"identifier": "nobody", "password": "nope"})
        self.assertEqual((a.status_code, a.json()), (b.status_code, b.json()))

    def test_five_wrong_passwords_lock_the_account(self):
        for _ in range(5):
            post(Client(), "/api/auth/login/", {"identifier": "ann", "password": "bad"})
        r = post(Client(), "/api/auth/login/", {"identifier": "ann", "password": PW})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(len(mail.outbox), 0)

    def test_wrong_code_five_times_burns_it(self):
        c = Client()
        post(c, "/api/auth/login/", {"identifier": "ann", "password": PW})
        for _ in range(5):
            self.assertEqual(post(c, "/api/auth/verify/", {"code": "000000"}).status_code, 401)
        import re
        real = re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)
        self.assertEqual(post(c, "/api/auth/verify/", {"code": real}).status_code, 401)

    def test_code_expires_and_works_only_once(self):
        c = Client()
        post(c, "/api/auth/login/", {"identifier": "ann", "password": PW})
        LoginCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        import re
        code = re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)
        self.assertEqual(post(c, "/api/auth/verify/", {"code": code}).status_code, 401)
        c2 = Client()
        self.assertEqual(sign_in(c2, "ann").status_code, 200)
        self.assertEqual(post(c2, "/api/auth/verify/", {"code": code}).status_code, 401)

    def test_codes_are_stored_hashed(self):
        post(Client(), "/api/auth/login/", {"identifier": "ann", "password": PW})
        import re
        code = re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)
        self.assertNotIn(code, LoginCode.objects.get().code_hash)

    def test_too_many_attempts_from_one_address_are_slowed(self):
        codes = [post(Client(), "/api/auth/login/", {"identifier": "x", "password": "y"}).status_code for _ in range(22)]
        self.assertEqual(codes[-1], 429)

    def test_logout_ends_the_session(self):
        c = Client()
        sign_in(c, "ann")
        self.assertEqual(c.get("/api/me/").status_code, 200)
        post(c, "/api/auth/logout/", {})
        self.assertEqual(c.get("/api/me/").status_code, 401)


class RolesAreSeparated(WorldTest):
    def test_signed_out_people_get_nothing(self):
        c = Client()
        for url in ("/api/doctors/", "/api/mine/", "/api/doctor/day/?date=2030-01-02", "/api/doctor/appt/?id=1"):
            self.assertEqual(c.get(url).status_code, 401, url)
        self.assertEqual(c.get("/doctor/").status_code, 302)

    def test_patients_cannot_use_doctor_screens_and_doctors_cannot_book(self):
        self.assertEqual(client_for(self.amina.user).get("/api/doctor/day/?date=2030-01-02").status_code, 403)
        self.assertEqual(client_for(self.ann.user).get("/api/doctors/").status_code, 403)

    def test_staff_without_clinical_role_cannot_open_notes(self):
        r = client_for(self.recep).get("/api/doctor/day/?date=2030-01-02")
        self.assertEqual(r.status_code, 403)


class Settings(SimpleTestCase):
    def test_security_settings(self):
        self.assertTrue(settings.PASSWORD_HASHERS[0].endswith("Argon2PasswordHasher"))
        self.assertEqual(settings.SESSION_COOKIE_AGE, 900)
        # the 15-minute idle timer is renewed by SessionRefreshMiddleware (at most once a minute), not on every request
        self.assertFalse(settings.SESSION_SAVE_EVERY_REQUEST)
        self.assertIn("scheduling.middleware.SessionRefreshMiddleware", settings.MIDDLEWARE)
