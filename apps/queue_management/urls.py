from django.urls import path

from . import views

app_name = "queue_management"

urlpatterns = [
    path("<uuid:appointment_id>/check-in/", views.CheckInView.as_view(), name="check_in"),
    path("doctor/<uuid:doctor_id>/call-next/", views.CallNextView.as_view(), name="call_next"),
    path("<uuid:appointment_id>/start-session/", views.StartSessionView.as_view(), name="start_session"),
    path("<uuid:appointment_id>/end-session/", views.EndSessionView.as_view(), name="end_session"),
    path("<uuid:appointment_id>/no-show/", views.MarkNoShowView.as_view(), name="no_show"),
]
