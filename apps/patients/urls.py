from django.urls import path

from . import views

app_name = "patients"

urlpatterns = [
    path("search/", views.PatientSearchView.as_view(), name="search"),
    path("create/", views.CreatePatientView.as_view(), name="create"),
    path("<uuid:patient_id>/status/", views.ChangePatientStatusView.as_view(), name="change_status"),
]
