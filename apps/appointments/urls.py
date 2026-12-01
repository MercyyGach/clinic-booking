from django.urls import path

from . import views

app_name = "appointments"

urlpatterns = [
    path("types/", views.AppointmentTypeListView.as_view(), name="types"),
    path("slots/", views.AvailableSlotsView.as_view(), name="slots"),
    path("book/", views.BookAppointmentView.as_view(), name="book"),
    path("book-for-patient/", views.StaffBookAppointmentView.as_view(), name="book_for_patient"),
    path("mine/", views.MyAppointmentsView.as_view(), name="mine"),
    path("mine/stats/", views.MyAppointmentStatsView.as_view(), name="mine_stats"),
    path("<uuid:appointment_id>/pdf/", views.AppointmentPdfView.as_view(), name="pdf"),
    path("<uuid:appointment_id>/cancel/", views.CancelAppointmentView.as_view(), name="cancel"),
    path("<uuid:appointment_id>/reschedule/", views.RescheduleAppointmentView.as_view(), name="reschedule"),
]
