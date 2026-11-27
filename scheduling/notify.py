"""Messages to people, by email and/or SMS.

sms_only_if_no_email=True is for private things like sign-in codes and activation links: they go to the
email address if there is one, and only fall back to SMS when there isn't.
"""
from django.core.mail import send_mail

from . import sms


def send(user, subject, body, sms_only_if_no_email=False):
    """Returns how it reached them: "email", "sms", or "sms_pending" (no email and SMS isn't set up or failed)."""
    how = None
    if user.email:
        send_mail(subject, body, None, [user.email])
        how = "email"
    if user.phone and (not user.email or not sms_only_if_no_email):
        ok, _ = sms.send(user.phone, body)
        if ok and how is None:
            how = "sms"
    if how is None:
        print(f"[SMS not available] to {user.phone}: {subject}")  # development only; message text is not logged
        how = "sms_pending"
    return how
