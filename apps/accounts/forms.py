"""
Forms for registration and MFA. Login itself uses Django's built-in
AuthenticationForm (see views.py) - no reason to reinvent well-tested
credential handling.
"""
from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import User


class PatientRegistrationForm(UserCreationForm):
    """
    Self-service registration - patients only. Receptionist and admin
    accounts are still admin-created only (least-privilege - nobody
    grants themselves operational access by signing up). Doctors CAN
    self-register (see DoctorRegistrationForm below), but that path
    grants no access at all until a superadmin approves the application -
    it's a different form precisely because it needs a different,
    much heavier gate on top of it.
    """
    email = forms.EmailField(required=True)
    phone_number = forms.CharField(required=False, max_length=20)
    date_of_birth = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    consent_given = forms.BooleanField(
        required=True,
        label="I consent to the facility collecting and processing my personal "
        "and health information to provide care and manage appointments.",
    )

    class Meta:
        model = User
        fields = ("username", "email", "password1", "password2")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.role = User.Role.PATIENT
        # Inactive until email verification completes - see tokens.py / views.py.
        user.is_active = False
        if commit:
            user.save()
        return user


class DoctorRegistrationForm(UserCreationForm):
    """
    Self-service DOCTOR application. Deliberately still a "form", not
    "instant access" - see apps.doctors.permissions.is_approved_doctor.
    Email verification (same flow as patients) only proves control of
    the inbox; approval is a separate, superadmin-only action on top of
    that. Nothing this form submits is trusted as proof of being a real
    doctor - the professional fields below exist so a superadmin has
    something concrete to actually verify before approving.
    """
    email = forms.EmailField(required=True)
    department = forms.ModelChoiceField(queryset=None)
    medical_registration_number = forms.CharField(max_length=100)
    qualifications = forms.CharField(widget=forms.Textarea, required=False)
    years_of_experience = forms.IntegerField(required=False, min_value=0)

    class Meta:
        model = User
        fields = ("username", "email", "password1", "password2")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.doctors.models import Department
        self.fields["department"].queryset = Department.objects.all()

    def clean_medical_registration_number(self):
        from apps.doctors.models import Doctor
        value = self.cleaned_data["medical_registration_number"].strip()
        if Doctor.objects.filter(medical_registration_number=value).exists():
            raise forms.ValidationError("An application with this registration number already exists.")
        return value

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.role = User.Role.DOCTOR
        user.is_active = False  # same email-verification gate as patients
        if commit:
            user.save()
        return user


class MFASetupVerifyForm(forms.Form):
    token = forms.CharField(
        max_length=6,
        min_length=6,
        label="6-digit code",
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}),
    )


class MFAChallengeForm(forms.Form):
    token = forms.CharField(
        max_length=6,
        min_length=6,
        label="6-digit code from your authenticator app",
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}),
    )


class StaffCreationForm(forms.Form):
    """
    Admin-only. Deliberately not a ModelForm against User - staff accounts
    always need a role and, for doctors, a linked Doctor profile created
    in the same step, which a plain ModelForm doesn't express well.

    No password field: the account is created with an unusable password
    and the new staff member sets their own via the emailed link (see
    create_staff_view). The admin creating the account should never know
    or choose another person's password.
    """
    STAFF_ROLE_CHOICES = [
        (User.Role.DOCTOR, "Doctor"),
        (User.Role.RECEPTIONIST, "Receptionist"),
        (User.Role.ADMIN, "Administrator"),
    ]

    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    role = forms.ChoiceField(choices=STAFF_ROLE_CHOICES)

    # Only required/used when role == doctor.
    department = forms.ModelChoiceField(queryset=None, required=False)
    specialties = forms.ModelMultipleChoiceField(queryset=None, required=False)
    bio = forms.CharField(widget=forms.Textarea, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Imported inside __init__, not at module level, to avoid the
        # accounts app importing doctors app models before Django's app
        # registry has fully loaded both.
        from apps.doctors.models import Department, Specialty

        self.fields["department"].queryset = Department.objects.all()
        self.fields["specialties"].queryset = Specialty.objects.all()

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("role") == User.Role.DOCTOR and not cleaned.get("department"):
            self.add_error("department", "A department is required for doctor accounts.")
        if User.objects.filter(username=cleaned.get("username")).exists():
            self.add_error("username", "That username is already taken.")
        return cleaned
