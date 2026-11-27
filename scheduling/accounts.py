"""Sign-in: identifier (email, username or phone) + password, then a 6-digit code sent by email."""
import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import login, logout
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.core import signing
from django.core.mail import send_mail
from django.db.models import Q
from django.utils import timezone

from . import audit, notify
from .models import LoginCode, User

CODE_MINUTES, MAX_CODE_TRIES = 10, 5
MAX_PASSWORD_TRIES, LOCK_MINUTES = 5, 15
GENERIC = "Those details don't match an account. Please check them and try again."
_dummy = None


class AuthError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def normalise_phone(raw):
    """0712 345 678, 712345678 and +254712345678 all become +254712345678."""
    d = re.sub(r"[^\d+]", "", raw)
    if d.startswith("+254"):
        return d
    d = d.lstrip("+")
    if d.startswith("254"):
        return "+" + d
    if d.startswith("0"):
        return "+254" + d[1:]
    if len(d) == 9:
        return "+254" + d
    return None


def find_user(identifier):
    ident = identifier.strip()
    q = Q(email__iexact=ident) | Q(username__iexact=ident)
    phone = normalise_phone(ident) if "@" not in ident else None
    if phone:
        q |= Q(phone=phone)
    return User.objects.filter(q, is_active=True).first()


def throttle(key, limit, seconds):
    n = cache.get(key, 0) + 1
    cache.set(key, n, seconds)
    if n > limit:
        raise AuthError("Too many attempts. Please wait a few minutes and try again.", 429)


def _hash(user, code):
    return hmac.new(settings.SECRET_KEY.encode(), f"{user.pk}:{code}".encode(), hashlib.sha256).hexdigest()


def _send_code(user):
    code = f"{secrets.randbelow(10**6):06d}"
    LoginCode.objects.filter(user=user, used=False).update(used=True)
    LoginCode.objects.create(user=user, code_hash=_hash(user, code), expires_at=timezone.now() + timedelta(minutes=CODE_MINUTES))
    body = f"Your sign-in code is {code}. It works for {CODE_MINUTES} minutes. If you didn't try to sign in, ignore this message."
    if notify.send(user, "Your sign-in code", body, sms_only_if_no_email=True) == "sms_pending" and settings.DEBUG:
        print(f"[development only] sign-in code for {user.phone}: {code}")


def start_login(request, identifier, password):
    global _dummy
    ip = request.META.get("REMOTE_ADDR", "")
    throttle(f"login:{ip}", 20, 600)
    user, now = find_user(identifier or ""), timezone.now()
    if not user:
        _dummy = _dummy or make_password("not-a-real-password")
        check_password(password or "", _dummy)  # same work either way, so timing doesn't reveal accounts
        raise AuthError(GENERIC, 401)
    if user.locked_until and user.locked_until > now:
        raise AuthError(GENERIC, 401)
    if not user.check_password(password or ""):
        user.failed_logins += 1
        if user.failed_logins >= MAX_PASSWORD_TRIES:
            user.failed_logins, user.locked_until = 0, now + timedelta(minutes=LOCK_MINUTES)
            audit.record(audit.Actor(user, ip), "account_locked", f"user:{user.pk}")
        user.save(update_fields=["failed_logins", "locked_until"])
        raise AuthError(GENERIC, 401)
    user.failed_logins, user.locked_until = 0, None
    user.save(update_fields=["failed_logins", "locked_until"])
    _send_code(user)
    request.session["pending_uid"], request.session["pending_at"] = user.pk, now.timestamp()


def resend(request):
    uid = request.session.get("pending_uid")
    user = User.objects.filter(pk=uid, is_active=True).first() if uid else None
    if not user:
        raise AuthError("Your sign-in session expired. Please start again.", 401)
    throttle(f"resend:{user.pk}", 3, 600)
    _send_code(user)


def verify(request, code):
    uid, at = request.session.get("pending_uid"), request.session.get("pending_at", 0)
    now = timezone.now()
    if not uid or now.timestamp() - at > CODE_MINUTES * 60:
        raise AuthError("Your sign-in session expired. Please start again.", 401)
    user = User.objects.filter(pk=uid, is_active=True).first()
    lc = LoginCode.objects.filter(user=user, used=False, expires_at__gt=now).order_by("-id").first() if user else None
    if not lc or lc.attempts >= MAX_CODE_TRIES:
        raise AuthError("That code has expired. Ask for a new one.", 401)
    lc.attempts += 1
    lc.save(update_fields=["attempts"])
    if not hmac.compare_digest(lc.code_hash, _hash(user, re.sub(r"\D", "", code or ""))):
        raise AuthError("That code isn't right. Please check it and try again.", 401)
    lc.used = True
    lc.save(update_fields=["used"])
    request.session.pop("pending_uid", None)
    request.session.pop("pending_at", None)
    login(request, user)  # also gives the browser a fresh session id
    audit.record(audit.actor_from(request), "login", f"user:{user.pk}")
    return user


def sign_out(request):
    if request.user.is_authenticated:
        audit.record(audit.actor_from(request), "logout", f"user:{request.user.pk}")
    logout(request)


# ---------- activation links (patients and staff set their own password; nobody else ever knows it) ----------
ACTIVATION_DAYS = 3


def activation_link(user):
    token = signing.dumps({"u": user.pk, "p": user.password[-12:]}, salt="activate")  # stops working once the password changes
    return f"{settings.SITE_URL}/activate/{token}/"


def user_for_token(token):
    try:
        data = signing.loads(token, salt="activate", max_age=ACTIVATION_DAYS * 86400)
    except signing.BadSignature:
        raise AuthError("This link has expired or was already used. Ask the clinic for a new one.", 400)
    user = User.objects.filter(pk=data["u"], is_active=True).first()
    if not user or user.password[-12:] != data["p"]:
        raise AuthError("This link has expired or was already used. Ask the clinic for a new one.", 400)
    return user


def activate(token, password):
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError
    user = user_for_token(token)
    try:
        validate_password(password or "", user)
    except ValidationError as e:
        raise AuthError(" ".join(e.messages), 400)
    user.set_password(password)
    user.failed_logins, user.locked_until = 0, None
    user.save()
    audit.record(audit.Actor(user, ""), "account_activated", f"user:{user.pk}")
