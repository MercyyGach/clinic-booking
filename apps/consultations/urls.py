from django.urls import path

from . import views

app_name = "consultations"

urlpatterns = [
    path("start/<uuid:appointment_id>/", views.StartConsultationView.as_view(), name="start"),
    path("<uuid:consultation_id>/", views.ConsultationDetailView.as_view(), name="detail"),
    path("<uuid:consultation_id>/first-visit/", views.SaveFirstVisitIntakeView.as_view(), name="first_visit"),
    path("<uuid:consultation_id>/follow-up/", views.SaveFollowUpNoteView.as_view(), name="follow_up"),
    path("<uuid:consultation_id>/medications/", views.AddMedicationView.as_view(), name="medications"),
    path("<uuid:consultation_id>/end/", views.EndConsultationView.as_view(), name="end"),
    path("<uuid:consultation_id>/pdf/", views.ConsultationPdfView.as_view(), name="pdf"),
]
