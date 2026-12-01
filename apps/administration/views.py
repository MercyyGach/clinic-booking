import datetime

from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasRole

from .reports import get_report_summary


class ReportSummaryView(APIView):
    """GET /api/reports/summary/?start=YYYY-MM-DD&end=YYYY-MM-DD - admin-only.
    Defaults to the last 30 days when no range is given."""
    permission_classes = [HasRole.for_roles("admin")]

    def get(self, request):
        end = request.query_params.get("end")
        start = request.query_params.get("start")
        end_date = datetime.date.fromisoformat(end) if end else datetime.date.today()
        start_date = datetime.date.fromisoformat(start) if start else end_date - datetime.timedelta(days=30)
        return Response(get_report_summary(start_date, end_date))
