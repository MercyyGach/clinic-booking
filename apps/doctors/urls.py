from django.urls import path

from . import views

app_name = "doctors"

urlpatterns = [
    path("", views.DoctorListView.as_view(), name="list"),
    path("<uuid:doctor_id>/today-availability/", views.DoctorTodayAvailabilityView.as_view(), name="today_availability"),
    path("<uuid:doctor_id>/session-stats/", views.DoctorSessionStatsView.as_view(), name="session_stats"),
    path("applications/", views.DoctorApplicationListView.as_view(), name="applications"),
    path("applications/<uuid:doctor_id>/approve/", views.ApproveDoctorApplicationView.as_view(), name="approve"),
    path("applications/<uuid:doctor_id>/reject/", views.RejectDoctorApplicationView.as_view(), name="reject"),
]
