"""python manage.py sms_test 0712345678  : sends one test text and says whether Africa's Talking accepted it."""
from django.core.management.base import BaseCommand, CommandError

from scheduling import accounts, sms


class Command(BaseCommand):
    help = "Send a test SMS to check the Africa's Talking settings."

    def add_arguments(self, parser):
        parser.add_argument("phone")

    def handle(self, *args, phone, **opts):
        if not sms.configured():
            raise CommandError("AT_USERNAME and AT_API_KEY are not set.")
        number = accounts.normalise_phone(phone)
        if not number:
            raise CommandError("That doesn't look like a Kenyan phone number.")
        ok, detail = sms.send(number, "Test message from the clinic booking system.")
        self.stdout.write(("Accepted by Africa's Talking: " if ok else "NOT accepted: ") + detail)
