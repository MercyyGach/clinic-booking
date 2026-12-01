from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

app_name = "accounts"

urlpatterns = [
    path("register/", views.register_view, name="register"),
    path("register/doctor/", views.doctor_register_view, name="register_doctor"),
    path("verify-email/sent/", views.verify_email_sent_view, name="verify_email_sent"),
    path("verify-email/<uidb64>/<token>/", views.verify_email_view, name="verify_email"),

    path("staff/create/", views.CreateStaffView.as_view(), name="create_staff"),
    path("doctors/applications/", views.doctor_applications_page, name="doctor_applications_page"),
    path("patients/manage/", views.manage_patients_page, name="manage_patients_page"),
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("mfa/setup/", views.MFASetupView.as_view(), name="mfa_setup"),
    path("mfa/verify/", views.MFAVerifyView.as_view(), name="mfa_verify"),

    path("", views.home_view, name="home"),
    path("appointments/book/", views.book_appointment_page, name="book_appointment_page"),
    path("appointments/book-for-patient/", views.book_for_patient_page, name="book_for_patient_page"),

    # Django's built-in password reset flow - our templates, their
    # battle-tested token handling and view logic. success_url is
    # overridden on each view because Django's own defaults
    # (reverse_lazy("password_reset_done") etc.) are unnamespaced and
    # would 500 under our "accounts:" namespace otherwise.
    path(
        "password-reset/",
        auth_views.PasswordResetView.as_view(
            template_name="registration/password_reset_form.html",
            email_template_name="registration/password_reset_email.html",
            success_url=reverse_lazy("accounts:password_reset_done"),
        ),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(template_name="registration/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="registration/password_reset_confirm.html",
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(template_name="registration/password_reset_complete.html"),
        name="password_reset_complete",
    ),
]
