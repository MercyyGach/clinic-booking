"""
Token generator for email-verification links.

Subclasses Django's PasswordResetTokenGenerator rather than writing a new
signing scheme from scratch - it's the same well-tested HMAC-based,
time-limited, single-use-per-state-change approach Django already uses
for password resets, just keyed on a different field so a password-reset
token can't be replayed as a verification token or vice versa.
"""
from django.contrib.auth.tokens import PasswordResetTokenGenerator


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    def _make_hash_value(self, user, timestamp):
        # Including email_verified_at means the token automatically
        # invalidates itself once used once - after verification, this
        # field is no longer empty, so the same link can't be replayed.
        return f"{user.pk}{timestamp}{user.email_verified_at}"


email_verification_token = EmailVerificationTokenGenerator()
