from django.urls import path

from . import views

app_name = "administration"

urlpatterns = [
    path("summary/", views.ReportSummaryView.as_view(), name="report_summary"),
]
