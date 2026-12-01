"""
Authentication views: registration, email verification, login with MFA
for privileged roles, MFA enrollment/challenge, logout, and a placeholder
post-login landing page (real dashboards arrive in a later milestone).

Password reset is NOT reimplemented here - Django's built-in
PasswordResetView/Done/Confirm/Complete are wired directly in urls.py with
our own templates. They're well-tested; there's no security upside to
writing a custom version.
"""
import base64
import io

import pyotp
import qrcode
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.views import LoginView as DjangoLoginView
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views import View
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from apps.patients.models import Patient

from .forms import (
    DoctorRegistrationForm,
    MFAChallengeForm,
    MFASetupVerifyForm,
    PatientRegistrationForm,
    StaffCreationForm,
)
from .models import User
from .permissions import role_required
from .tokens import email_verification_token

# Roles that must complete MFA before a session is granted. Patients are
# excluded deliberately - MFA on every patient login would be a real
# adoption barrier for the population this system serves, for a role that
# only ever accesses their own data (least additional risk reduction for
# the friction cost). Revisit if patient-side risk profile changes.
PRIVILEGED_ROLES = {User.Role.DOCTOR, User.Role.RECEPTIONIST, User.Role.ADMIN}


def _send_verification_email(request, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = email_verification_token.make_token(user)
    verify_url = request.build_absolute_uri(
        reverse("accounts:verify_email", kwargs={"uidb64": uid, "token": token})
    )
    subject = "Verify your account"
    body = render_to_string(
        "accounts/emails/verification_email.txt",
        {"user": user, "verify_url": verify_url},
    )
    # DEV NOTE: EMAIL_BACKEND is the console backend in dev.py, so this
    # prints to the runserver terminal instead of sending a real email.
    # This gets replaced by a call through the notifications app (once
    # that milestone exists) so sending goes through the same
    # provider-agnostic, queued path as every other notification.
    send_mail(subject, body, None, [user.email])


@ratelimit(key="ip", rate="10/m", method="POST", block=True)
def register_view(request):
    if request.method == "POST":
        form = PatientRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            Patient.objects.create(
                user=user,
                phone_number=form.cleaned_data.get("phone_number", ""),
                date_of_birth=form.cleaned_data.get("date_of_birth"),
                consent_given_at=timezone.now(),
            )
            _send_verification_email(request, user)
            return redirect("accounts:verify_email_sent")
    else:
        form = PatientRegistrationForm()
    return render(request, "accounts/register.html", {"form": form})


@ratelimit(key="ip", rate="10/m", method="POST", block=True)
def doctor_register_view(request):
    """
    Doctor self-registration. Same email-verification mechanics as
    patient registration (same token generator, same "check your email"
    page) - but verifying an email only ever proves control of an inbox.
    The Doctor row this creates starts PENDING and is invisible/inert
    everywhere (booking lists, clinical actions, queue) until a
    superadmin explicitly approves it - see apps.doctors.permissions.
    """
    from apps.doctors.models import Doctor

    if request.method == "POST":
        form = DoctorRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            Doctor.objects.create(
                user=user,
                department=form.cleaned_data["department"],
                medical_registration_number=form.cleaned_data["medical_registration_number"],
                qualifications=form.cleaned_data.get("qualifications", ""),
                years_of_experience=form.cleaned_data.get("years_of_experience"),
                application_status=Doctor.ApplicationStatus.PENDING,
            )
            _send_verification_email(request, user)
            return redirect("accounts:verify_email_sent")
    else:
        form = DoctorRegistrationForm()
    return render(request, "accounts/register_doctor.html", {"form": form})


def verify_email_sent_view(request):
    return render(request, "accounts/verify_email_sent.html")


@ratelimit(key="ip", rate="10/m", block=True)
def verify_email_view(request, uidb64, token):
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is not None and email_verification_token.check_token(user, token):
        user.is_active = True
        user.email_verified_at = timezone.now()
        user.save(update_fields=["is_active", "email_verified_at"])
        messages.success(request, "Your email is verified. You can log in now.")
        return redirect("accounts:login")

    return render(request, "accounts/verify_email_invalid.html", status=400)


@method_decorator(ratelimit(key="ip", rate="10/5m", method="POST", block=True), name="post")
class LoginView(DjangoLoginView):
    """
    Wraps Django's LoginView so that a successful username/password check
    does NOT immediately grant a session for privileged roles - it hands
    off to MFA setup (first time) or MFA challenge (already enrolled)
    instead, and only calls auth_login() once that second factor clears.
    """
    template_name = "accounts/login.html"
    authentication_form = AuthenticationForm

    def form_valid(self, form):
        user = form.get_user()
        from apps.audit.services import log_action
        log_action(actor=user, action="login_success", resource_type="user", resource_id=user.pk, request=self.request)

        if user.role in PRIVILEGED_ROLES:
            self.request.session["pre_mfa_user_id"] = str(user.pk)
            if user.mfa_enabled:
                return redirect("accounts:mfa_verify")
            return redirect("accounts:mfa_setup")
        auth_login(self.request, user)
        return redirect("accounts:home")

    def form_invalid(self, form):
        from apps.audit.services import log_action
        log_action(
            username_attempted=self.request.POST.get("username", ""),
            action="login_failed",
            request=self.request,
        )
        return super().form_invalid(form)


@method_decorator(ratelimit(key="ip", rate="10/5m", method="POST", block=True), name="post")
class MFASetupView(View):
    """
    Forced enrollment for privileged roles that haven't set up MFA yet.
    The TOTP secret is kept in the session (not saved to the user) until
    the person proves they can generate a valid code with it - otherwise
    a half-completed setup would leave mfa_enabled=False but a secret
    already stored, which is just confusing state to reason about later.
    """
    def _pending_user(self, request):
        if request.user.is_authenticated:
            return request.user
        user_id = request.session.get("pre_mfa_user_id")
        if not user_id:
            return None
        return User.objects.filter(pk=user_id).first()

    def get(self, request):
        user = self._pending_user(request)
        if user is None:
            return redirect("accounts:login")

        secret = request.session.get("mfa_setup_secret")
        if not secret:
            secret = pyotp.random_base32()
            request.session["mfa_setup_secret"] = secret

        totp = pyotp.TOTP(secret)
        provisioning_uri = totp.provisioning_uri(
            name=user.email or user.username, issuer_name="Clinique"
        )
        qr_img = qrcode.make(provisioning_uri)
        buf = io.BytesIO()
        qr_img.save(buf, format="PNG")
        qr_b64 = base64.b64encode(buf.getvalue()).decode()

        return render(
            request,
            "accounts/mfa_setup.html",
            {"form": MFASetupVerifyForm(), "qr_b64": qr_b64, "secret": secret},
        )

    def post(self, request):
        user = self._pending_user(request)
        if user is None:
            return redirect("accounts:login")

        secret = request.session.get("mfa_setup_secret")
        form = MFASetupVerifyForm(request.POST)
        if secret and form.is_valid():
            totp = pyotp.TOTP(secret)
            if totp.verify(form.cleaned_data["token"], valid_window=1):
                from .crypto import encrypt_mfa_secret
                user.mfa_secret = encrypt_mfa_secret(secret)
                user.mfa_enabled = True
                user.save(update_fields=["mfa_secret", "mfa_enabled"])
                del request.session["mfa_setup_secret"]

                if not request.user.is_authenticated:
                    # This was a forced enrollment mid-login - complete it now.
                    request.session.pop("pre_mfa_user_id", None)
                    auth_login(request, user)
                    return redirect("accounts:home")

                messages.success(request, "Two-factor authentication is now enabled.")
                return redirect("accounts:home")

            form.add_error("token", "That code didn't match. Try again.")

        qr_img = qrcode.make(pyotp.TOTP(secret).provisioning_uri(
            name=user.email or user.username, issuer_name="Clinique"
        ))
        buf = io.BytesIO()
        qr_img.save(buf, format="PNG")
        qr_b64 = base64.b64encode(buf.getvalue()).decode()
        return render(
            request, "accounts/mfa_setup.html", {"form": form, "qr_b64": qr_b64, "secret": secret}
        )


@method_decorator(ratelimit(key="ip", rate="10/5m", method="POST", block=True), name="post")
class MFAVerifyView(View):
    """Second-factor challenge for privileged users who already enrolled."""

    def get(self, request):
        if not request.session.get("pre_mfa_user_id"):
            return redirect("accounts:login")
        return render(request, "accounts/mfa_verify.html", {"form": MFAChallengeForm()})

    def post(self, request):
        user_id = request.session.get("pre_mfa_user_id")
        if not user_id:
            return redirect("accounts:login")
        user = User.objects.filter(pk=user_id).first()
        form = MFAChallengeForm(request.POST)
        if user and form.is_valid():
            from .crypto import decrypt_mfa_secret
            totp = pyotp.TOTP(decrypt_mfa_secret(user.mfa_secret))
            if totp.verify(form.cleaned_data["token"], valid_window=1):
                request.session.pop("pre_mfa_user_id", None)
                auth_login(request, user)
                return redirect("accounts:home")
            form.add_error("token", "That code didn't match. Try again.")
        return render(request, "accounts/mfa_verify.html", {"form": form})


@method_decorator(role_required("admin"), name="dispatch")
class CreateStaffView(View):
    """
    Admin-only staff account creation. Handles the two-model creation
    (User + Doctor profile) inside one transaction so a failure partway
    through never leaves an orphaned User with no profile, and sends the
    password-set invitation - the admin never sets or sees the new
    account's password.
    """

    def get(self, request):
        return render(request, "accounts/create_staff.html", {"form": StaffCreationForm()})

    def post(self, request):
        form = StaffCreationForm(request.POST)
        if not form.is_valid():
            return render(request, "accounts/create_staff.html", {"form": form})

        with transaction.atomic():
            user = User.objects.create(
                username=form.cleaned_data["username"],
                email=form.cleaned_data["email"],
                first_name=form.cleaned_data.get("first_name", ""),
                last_name=form.cleaned_data.get("last_name", ""),
                role=form.cleaned_data["role"],
                is_active=True,  # admin-created accounts skip email verification -
                                 # the admin already confirmed this is a real person
            )
            user.set_unusable_password()
            user.save()

            if form.cleaned_data["role"] == User.Role.DOCTOR:
                from apps.doctors.models import Doctor

                doctor = Doctor.objects.create(
                    user=user,
                    department=form.cleaned_data["department"],
                    bio=form.cleaned_data.get("bio", ""),
                    # An admin creating this account directly IS the
                    # vetting step - no separate self-registration
                    # approval is needed on top of it. Self-registered
                    # doctors (a different flow) default to PENDING and
                    # require an explicit superadmin approval instead.
                    application_status=Doctor.ApplicationStatus.APPROVED,
                    reviewed_by=request.user,
                    reviewed_at=timezone.now(),
                )
                doctor.specialties.set(form.cleaned_data.get("specialties", []))

        self._send_invitation_email(request, user)
        from apps.audit.services import log_action
        log_action(
            actor=request.user, action="staff_account_created", resource_type="user",
            resource_id=user.pk, metadata={"role": user.role, "created_username": user.username},
            request=request,
        )
        messages.success(request, f"Account created for {user.username}. An invitation email was sent.")
        return redirect("accounts:create_staff")

    def _send_invitation_email(self, request, user):
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        # Reuses Django's own password-reset token generator and confirm
        # view - it works identically for "set your first password" as it
        # does for "reset a forgotten one", since both start from an
        # unusable/changed password hash.
        token = default_token_generator.make_token(user)
        set_password_url = request.build_absolute_uri(
            reverse("accounts:password_reset_confirm", kwargs={"uidb64": uid, "token": token})
        )
        subject = "You've been added to Clinique"
        body = render_to_string(
            "accounts/emails/staff_invitation_email.txt",
            {"user": user, "set_password_url": set_password_url},
        )
        send_mail(subject, body, None, [user.email])


def logout_view(request):
    from apps.audit.services import log_action
    if request.user.is_authenticated:
        log_action(actor=request.user, action="logout", resource_type="user", resource_id=request.user.pk, request=request)
    auth_logout(request)
    return redirect("accounts:login")


@require_http_methods(["GET"])
def home_view(request):
    if not request.user.is_authenticated:
        return redirect("accounts:login")

    from . import dashboards

    role = request.user.role
    if role == User.Role.PATIENT:
        context = dashboards.patient_dashboard_context(request.user)
        template = "dashboards/patient.html"
    elif role == User.Role.DOCTOR:
        from apps.doctors.models import Doctor
        doctor_profile = getattr(request.user, "doctor_profile", None)
        if doctor_profile is None or doctor_profile.application_status != Doctor.ApplicationStatus.APPROVED:
            # A pending or rejected doctor gets a status page, never the
            # real dashboard - this is the UI-level reflection of the
            # server-side gate in apps.doctors.permissions.is_approved_doctor,
            # not a substitute for it. Every actual clinical/queue/booking
            # endpoint enforces this independently.
            return render(request, "dashboards/doctor_pending.html", {
                "user": request.user, "doctor": doctor_profile,
            })
        context = dashboards.doctor_dashboard_context(request.user)
        template = "dashboards/doctor.html"
    else:  # receptionist, admin
        context = dashboards.staff_dashboard_context(request.user)
        template = "dashboards/staff.html"

    context["user"] = request.user
    return render(request, template, context)


@role_required("patient")
def book_appointment_page(request):
    """
    Server-rendered shell for the patient booking flow - the page itself
    has no data baked in; it calls the existing JSON APIs (doctor list,
    appointment types, available slots, book - all built since Milestone
    4/9) via JS. This was the actual gap: the booking backend has existed
    for a while, the patient dashboard just never linked to anything
    that used it.
    """
    return render(request, "dashboards/book_appointment.html", {"user": request.user})


@role_required("receptionist", "doctor", "admin")
def book_for_patient_page(request):
    """
    Serves two related needs from one page, since they share the same
    underlying question ("what's open, and can I put someone in it?"):
    - A doctor sees their OWN open slots (locked to their own schedule -
      "what the doctor asked for: seeing available slots like a patient
      does) and can register a walk-in directly.
    - A receptionist/admin can do the same for ANY doctor, which is the
      actual front-desk booking workflow.
    """
    doctor_profile = getattr(request.user, "doctor_profile", None)
    context = {
        "user": request.user,
        "doctor_locked": request.user.role == "doctor",
        "locked_doctor_id": str(doctor_profile.id) if doctor_profile else "",
        "locked_doctor_name": (
            doctor_profile.user.get_full_name() or doctor_profile.user.username
        ) if doctor_profile else "",
    }
    return render(request, "dashboards/book_for_patient.html", context)


@role_required("admin")
def doctor_applications_page(request):
    return render(request, "dashboards/doctor_applications.html", {"user": request.user})


@role_required("receptionist", "doctor", "admin")
def manage_patients_page(request):
    """
    Register a walk-in patient, or find a patient and set their status
    (the system's version of "remove a patient": status -> inactive,
    nothing deleted). role_required only checks the role tag, so a
    pending self-registered doctor is bounced to the home view here,
    which shows them their application-status page.
    """
    if request.user.role == "doctor":
        from apps.doctors.permissions import is_approved_doctor
        if not is_approved_doctor(request.user):
            return redirect("accounts:home")
    return render(request, "dashboards/manage_patients.html", {"user": request.user})
