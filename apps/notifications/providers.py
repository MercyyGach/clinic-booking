"""
Provider abstraction (brief section 21 - "make the notification provider
configurable, do not hard-code one provider").

Email uses Django's own send_mail, which already respects EMAIL_BACKEND -
console in dev, real SMTP in staging/prod (see Milestone 2's settings).

SMS has no real gateway credentials in this project - ConsoleSMSProvider
logs instead of sending, so the whole notification pipeline (creation,
status tracking, retries) works end-to-end in dev/testing without an
account with Africa's Talking, Twilio, or any other provider. Swapping in
a real one means writing one more class with a .send(notification) method
and pointing get_provider() at it - nothing else in the system changes.
"""
import logging

from django.core.mail import send_mail

from .models import NotificationChannel

logger = logging.getLogger("notifications")


class NotificationProvider:
    def send(self, notification):
        raise NotImplementedError


class EmailProvider(NotificationProvider):
    def send(self, notification):
        send_mail(notification.subject, notification.body, None, [notification.recipient.email])


class ConsoleSMSProvider(NotificationProvider):
    """
    PRODUCTION NOTE: replace with a real SMS gateway (e.g. Africa's
    Talking, which is commonly used for Kenya-based systems) before
    production use. This provider only logs - no SMS is actually sent.
    """
    def send(self, notification):
        logger.info("[SMS to %s] %s", notification.recipient, notification.body)


def get_provider(channel):
    return {
        NotificationChannel.EMAIL: EmailProvider(),
        NotificationChannel.SMS: ConsoleSMSProvider(),
    }[channel]
