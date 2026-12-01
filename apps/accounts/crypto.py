"""
Encryption for the MFA TOTP secret at rest - addresses the PRODUCTION
NOTE left in models.py back in Milestone 2 ("this is stored in cleartext
for now"). Uses Fernet (symmetric, authenticated encryption) keyed from
MFA_ENCRYPTION_KEY, which must never be the same value as SECRET_KEY and
must never be committed - see .env.example.

This does NOT protect against a fully compromised application server
(the key is right there in the environment) - it protects against the
much more common case of a database backup or leaked SQL dump exposing
every user's second factor. Real production hardening would move this
key into a proper KMS/secrets manager; this is the meaningful
improvement available without adding a cloud-provider dependency to the
project.
"""
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet():
    return Fernet(settings.MFA_ENCRYPTION_KEY.encode())


def encrypt_mfa_secret(plain_secret: str) -> str:
    return _fernet().encrypt(plain_secret.encode()).decode()


def decrypt_mfa_secret(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken:
        # Should only happen if MFA_ENCRYPTION_KEY was rotated without a
        # migration path for existing secrets - fail loudly rather than
        # silently treating a garbled secret as a valid TOTP seed.
        raise ValueError("Stored MFA secret could not be decrypted - check MFA_ENCRYPTION_KEY.")
