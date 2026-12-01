import json
from datetime import date
from functools import wraps

from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_GET, require_POST

from . import accounts, audit, branding, dashboard, records, reports_pdf, services, staff, waitlist
from .engine import TZ

SIGNED_OUT = "Please sign in."
NO_ACCESS = "You don't have access to this."


def _body(request):
    try:
        data = json.loads(request.body or b"{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _fail(e):
    return JsonResponse({"error": str(e)}, status=404 if isinstance(e, services.NotFound) else 400 if isinstance(e, services.Invalid) else 409)


def api_role(*roles):
    """Block the call unless the person is signed in with one of these roles."""
    def deco(fn):
        @wraps(fn)
        def inner(request, *a, **k):
            if not request.user.is_authenticated:
                return JsonResponse({"error": SIGNED_OUT}, status=401)
            if request.user.role not in roles:
                return JsonResponse({"error": NO_ACCESS}, status=403)
            return fn(request, *a, **k)
        return inner
    return deco


def _patient(request):
    return request.user.patient if hasattr(request.user, "patient") else None


def _doctor(request):
    return request.user.doctor if hasattr(request.user, "doctor") else None


def patient_api(fn):
    @wraps(fn)
    @api_role("patient")
    def inner(request, *a, **k):
        p = _patient(request)
        return fn(request, p, *a, **k) if p else JsonResponse({"error": NO_ACCESS}, status=403)
    return inner


def doctor_api(fn):
    @wraps(fn)
    @api_role("doctor")
    def inner(request, *a, **k):
        d = _doctor(request)
        return fn(request, d, *a, **k) if d else JsonResponse({"error": NO_ACCESS}, status=403)
    return inner


# ---------- pages ----------
def favicon(request):
    r = HttpResponse(branding.FAVICON_SVG, content_type="image/svg+xml")
    r["Cache-Control"] = "public, max-age=604800"
    return r


@gzip_page
@ensure_csrf_cookie
def login_page(request):
    return render(request, "scheduling/login.html")


@gzip_page
@ensure_csrf_cookie
def index(request):
    u = request.user
    if not u.is_authenticated:
        return HttpResponseRedirect("/login/")
    if u.role == "doctor":
        return HttpResponseRedirect("/doctor/")
    if u.role in ("receptionist", "clinic_admin"):
        return HttpResponseRedirect("/staff/")
    if u.role == "patient":
        return render(request, "scheduling/book.html", {"clinic": u.clinic})
    if u.role == "superadmin":
        return render(request, "scheduling/superadmin.html")
    return HttpResponse("<h1 style='font-family:sans-serif'>Clinique</h1><p style='font-family:sans-serif'>Signed in as "
                        + u.get_username().replace("<", "") + ".</p>")


@gzip_page
@ensure_csrf_cookie
def doctor_page(request):
    if not request.user.is_authenticated:
        return HttpResponseRedirect("/login/")
    if request.user.role != "doctor":
        return HttpResponseRedirect("/")
    return render(request, "scheduling/doctor.html", {"clinic": request.user.clinic})


# ---------- sign-in ----------
def _auth(fn):
    @wraps(fn)
    def inner(request):
        try:
            return fn(request)
        except accounts.AuthError as e:
            return JsonResponse({"error": str(e)}, status=e.status)
    return inner


@require_POST
@_auth
def auth_login(request):
    d = _body(request)
    accounts.start_login(request, str(d.get("identifier", "")), str(d.get("password", "")))
    return JsonResponse({"step": "code"})


@require_POST
@_auth
def auth_verify(request):
    user = accounts.verify(request, str(_body(request).get("code", "")))
    return JsonResponse({"next": {"doctor": "/doctor/", "receptionist": "/staff/", "clinic_admin": "/staff/"}.get(user.role, "/")})


@require_POST
@_auth
def auth_resend(request):
    accounts.resend(request)
    return JsonResponse({"ok": True})


@require_POST
def auth_logout(request):
    accounts.sign_out(request)
    return JsonResponse({"ok": True})


@require_GET
@api_role("superadmin", "clinic_admin", "receptionist", "doctor", "patient")
def me(request):
    u = request.user
    out = {"role": u.role, "name": u.get_username(), "today": timezone.now().astimezone(TZ).date().isoformat(),
           "clinic": u.clinic.name if u.clinic_id else None}
    if u.role == "patient" and _patient(request):
        p = _patient(request)
        out.update(name=p.full_name, kind=services.visit_kind(p))
    if u.role == "doctor" and _doctor(request):
        d = _doctor(request)
        out.update(name=d.name, doctor_id=d.pk, status=services.doctor_status_of(d))
    return JsonResponse(out)


# ---------- patient booking ----------
@require_GET
@patient_api
def doctors(request, patient):
    return JsonResponse({"today": timezone.now().astimezone(TZ).date().isoformat(), "name": patient.full_name, "clinic": patient.clinic.name,
                         "kind": services.visit_kind(patient), "doctors": services.doctor_cards(patient.clinic),
                         "cards": dashboard.patient_cards(patient)})


@require_GET
@patient_api
def day(request, patient):
    try:
        d = date.fromisoformat(request.GET["date"])
        return JsonResponse(services.patient_day(patient, request.GET["doctor"], d))
    except (KeyError, ValueError):
        return JsonResponse({"error": "Please choose a doctor and a day."}, status=400)
    except services.BookingError as e:
        return _fail(e)


@require_POST
@patient_api
def book(request, patient):
    data = _body(request)
    if not data:
        return JsonResponse({"error": "Please choose a doctor and a time."}, status=400)
    try:
        a = services.book(patient, data.get("doctor"), data.get("start"))
    except services.BookingError as e:
        return _fail(e)
    audit.record(audit.actor_from(request), "appointment_booked", f"appointment:{a.pk}", patient.clinic)
    return JsonResponse({"id": a.pk}, status=201)


@require_POST
@patient_api
def cancel(request, patient):
    try:
        services.cancel(patient, _body(request).get("id"), audit.actor_from(request))
    except services.BookingError as e:
        return _fail(e)
    return JsonResponse({"ok": True})


@require_GET
@patient_api
def mine(request, patient):
    return JsonResponse({"bookings": services.mine(patient)})


# ---------- doctor dashboard (the doctor is always the signed-in person, never a request parameter) ----------
@require_GET
@doctor_api
def doctor_day(request, doc):
    try:
        return JsonResponse({"appointments": services.day_appts(doc, date.fromisoformat(request.GET["date"]))})
    except (KeyError, ValueError):
        return JsonResponse({"error": "Choose a day."}, status=400)


@require_GET
@doctor_api
def doctor_appt(request, doc):
    try:
        return JsonResponse(services.detail(doc, request.GET.get("id"), audit.actor_from(request)))
    except services.BookingError as e:
        return _fail(e)


@require_POST
@doctor_api
def doctor_action(request, doc):
    data, actor = _body(request), audit.actor_from(request)
    try:
        action = str(data.get("action", ""))
        services.sign(doc, data.get("id"), actor) if action == "sign" else services.set_status(doc, data.get("id"), action, actor)
        return JsonResponse(services.detail(doc, data.get("id"), actor))
    except services.BookingError as e:
        return _fail(e)


@require_POST
@doctor_api
def doctor_save(request, doc):
    d = _body(request)
    try:
        services.save_notes(doc, d.get("id"), d.get("fields"), d.get("meds"), d.get("followup"), d.get("weeks"))
        return JsonResponse({"ok": True})
    except services.BookingError as e:
        return _fail(e)


@require_POST
@doctor_api
def doctor_addendum(request, doc):
    d, actor = _body(request), audit.actor_from(request)
    try:
        services.add_addendum(doc, d.get("id"), d.get("text"), actor)
        return JsonResponse(services.detail(doc, d.get("id"), actor))
    except services.BookingError as e:
        return _fail(e)


@require_POST
@doctor_api
def doctor_discharge(request, doc):
    d = _body(request)
    try:
        freed = services.discharge(doc, d.get("patient"), str(d.get("reason", "")), audit.actor_from(request))
        return JsonResponse({"ok": True, "cancelled": freed})
    except services.BookingError as e:
        return _fail(e)


# ---------- activation (set your own password from the emailed link) ----------
@gzip_page
@ensure_csrf_cookie
def activate_page(request, token):
    try:
        user = accounts.user_for_token(token)
        ctx = {"token": token, "valid": True, "name": user.get_username()}
    except accounts.AuthError as e:
        ctx = {"valid": False, "message": str(e)}
    return render(request, "scheduling/activate.html", ctx)


@require_POST
@_auth
def auth_activate(request):
    d = _body(request)
    accounts.activate(str(d.get("token", "")), str(d.get("password", "")))
    return JsonResponse({"ok": True})


# ---------- patient: waiting list and offers ----------
@require_GET
@patient_api
def waitlist_mine(request, patient):
    return JsonResponse({"entries": waitlist.mine(patient), "offers": waitlist.offers_for(patient)})


@require_POST
@patient_api
def waitlist_join(request, patient):
    d = _body(request)
    try:
        waitlist.join(patient, d.get("doctor"), date.fromisoformat(str(d.get("date", ""))), audit.actor_from(request))
        return JsonResponse({"ok": True}, status=201)
    except ValueError:
        return JsonResponse({"error": "Please choose a doctor and a day."}, status=400)
    except services.BookingError as e:
        return _fail(e)


@require_POST
@patient_api
def waitlist_leave(request, patient):
    try:
        waitlist.leave(patient, _body(request).get("id"), audit.actor_from(request))
        return JsonResponse({"ok": True})
    except services.BookingError as e:
        return _fail(e)


@require_POST
@patient_api
def offer_respond(request, patient):
    d = _body(request)
    try:
        a = waitlist.respond(patient, d.get("id"), bool(d.get("accept")), audit.actor_from(request))
        return JsonResponse({"booked": bool(a)})
    except services.BookingError as e:
        return _fail(e)


# ---------- doctor: freed times ----------
@require_GET
@doctor_api
def doctor_offers(request, doc):
    return JsonResponse({"offers": waitlist.pending_for_doctor(doc)})


@require_POST
@doctor_api
def doctor_offer_decide(request, doc):
    d = _body(request)
    try:
        waitlist.doctor_decide(doc, d.get("id"), str(d.get("choice", "")), audit.actor_from(request))
        return JsonResponse({"ok": True})
    except services.BookingError as e:
        return _fail(e)


# ---------- front desk and clinic admin ----------
def staff_api(admin_only=False):
    roles = ("clinic_admin",) if admin_only else ("receptionist", "clinic_admin")

    def deco(fn):
        @wraps(fn)
        @api_role(*roles)
        def inner(request, *a, **k):
            if not request.user.clinic_id:
                return JsonResponse({"error": NO_ACCESS}, status=403)
            try:
                return fn(request, request.user.clinic, audit.actor_from(request), *a, **k)
            except (KeyError, ValueError):
                return JsonResponse({"error": "Something is missing. Please check and try again."}, status=400)
            except services.BookingError as e:
                return _fail(e)
        return inner
    return deco


@gzip_page
@ensure_csrf_cookie
def staff_page(request):
    if not request.user.is_authenticated:
        return HttpResponseRedirect("/login/")
    if request.user.role not in ("receptionist", "clinic_admin") or not request.user.clinic_id:
        return HttpResponseRedirect("/")
    return render(request, "scheduling/staff.html", {"clinic": request.user.clinic})


@require_GET
@staff_api()
def staff_me(request, clinic, actor):
    return JsonResponse({"clinic": clinic.name, "role": request.user.role, "name": request.user.get_username(),
                         "today": timezone.now().astimezone(TZ).date().isoformat(), "doctors": services.doctor_cards(clinic),
                         "cards": dashboard.staff_cards(clinic, request.user.role)})


@require_GET
@staff_api()
def staff_board(request, clinic, actor):
    return JsonResponse({"visits": staff.board(clinic, date.fromisoformat(request.GET["date"]))})


@require_GET
@staff_api()
def staff_patients(request, clinic, actor):
    return JsonResponse({"patients": staff.search_patients(clinic, request.GET.get("q", ""))})


@require_POST
@staff_api()
def staff_register(request, clinic, actor):
    d = _body(request)
    out = staff.register_patient(clinic, actor, d.get("name"), d.get("phone"), d.get("email"), d.get("consent"))
    return JsonResponse(out, status=201)


@require_GET
@staff_api()
def staff_day(request, clinic, actor):
    g = request.GET
    return JsonResponse(staff.day_for(clinic, g["patient"], g["doctor"], date.fromisoformat(g["date"])))


@require_POST
@staff_api()
def staff_book(request, clinic, actor):
    d = _body(request)
    a = staff.book_for(clinic, d.get("patient"), d.get("doctor"), d.get("start"), actor)
    return JsonResponse({"id": a.pk}, status=201)


@require_POST
@staff_api()
def staff_checkin(request, clinic, actor):
    staff.check_in(clinic, _body(request).get("id"), actor)
    return JsonResponse({"ok": True})


@require_POST
@staff_api()
def staff_cancel(request, clinic, actor):
    d = _body(request)
    staff.cancel(clinic, d.get("id"), str(d.get("reason", "")), actor)
    return JsonResponse({"ok": True})


@require_GET
@staff_api(admin_only=True)
def admin_reports(request, clinic, actor):
    return JsonResponse(staff.reports(clinic))


@require_GET
@staff_api(admin_only=True)
def admin_team(request, clinic, actor):
    return JsonResponse({"team": staff.team(clinic)})


@require_POST
@staff_api(admin_only=True)
def admin_team_add(request, clinic, actor):
    d = _body(request)
    return JsonResponse(staff.add_team_member(clinic, actor, d.get("role"), d.get("name"), d.get("email"), d.get("phone"), d.get("specialty")), status=201)


# ---------- dashboards: one call for every role ----------
@require_GET
@never_cache
@api_role("superadmin", "clinic_admin", "receptionist", "doctor", "patient")
def dashboard_cards(request):
    u = request.user
    if u.role == "doctor" and _doctor(request):
        return JsonResponse({"cards": dashboard.doctor_cards(_doctor(request))})
    if u.role == "patient" and _patient(request):
        return JsonResponse({"cards": dashboard.patient_cards(_patient(request))})
    if u.role in ("clinic_admin", "receptionist") and u.clinic_id:
        return JsonResponse({"cards": dashboard.staff_cards(u.clinic, u.role)})
    if u.role == "superadmin":
        cards, clinics = dashboard.superadmin_overview()
        return JsonResponse({"cards": cards, "clinics": clinics})
    return JsonResponse({"error": NO_ACCESS}, status=403)


# ---------- doctor: everything the first screen needs, in one round trip ----------
def _next_weekday(day):
    from datetime import timedelta
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


@require_GET
@never_cache
@doctor_api
def doctor_home(request, doc):
    now = timezone.now()
    today = now.astimezone(TZ).date()
    try:
        day = date.fromisoformat(request.GET["date"]) if request.GET.get("date") else _next_weekday(today)
    except ValueError:
        return JsonResponse({"error": "Choose a day."}, status=400)
    return JsonResponse({
        "me": {"role": "doctor", "name": doc.name, "doctor_id": doc.pk, "status": services.doctor_status_of(doc, now), "today": today.isoformat(),
               "clinic": doc.clinic.name, "specialty": doc.specialty},
        "day": day.isoformat(), "appointments": services.day_appts(doc, day), "offers": waitlist.pending_for_doctor(doc, now),
        "cards": dashboard.doctor_cards(doc, now)})


# ---------- doctor: all of my patients, one patient's full history, PDF reports ----------
@require_GET
@never_cache
@doctor_api
def doctor_patients(request, doc):
    g = request.GET

    def num(key, default, hi):
        try:
            return max(0, min(int(g.get(key, default)), hi))
        except ValueError:
            return default
    return JsonResponse(records.my_patients(doc, g.get("q", ""), g.get("status", "any"), g.get("show", "all"), g.get("seen", "any"),
                                            g.get("sort", "name"), num("offset", 0, 100000), max(1, num("limit", records.LIMIT, 100))))


@require_GET
@never_cache
@doctor_api
def doctor_patient(request, doc):
    try:
        return JsonResponse(records.patient_profile(doc, request.GET.get("id"), audit.actor_from(request)))
    except services.BookingError as e:
        return _fail(e)


@require_GET
@never_cache
@doctor_api
def doctor_report(request, doc):
    """A PDF: one patient's full history (?patient=ID) or all of this doctor's patients (?patient=all)."""
    pid = request.GET.get("patient", "all")
    try:
        profs = records.export_profiles(doc, pid, audit.actor_from(request))
    except services.BookingError as e:
        return _fail(e)
    one = pid not in ("", "all", None)
    detail = "full" if one else ("summary" if request.GET.get("detail") == "summary" else "full")
    pdf = reports_pdf.build(doc, profs, "one" if one else "all", detail)
    stamp = timezone.now().astimezone(TZ).strftime("%Y%m%d")
    import re
    who = re.sub(r"[^a-z0-9]+", "-", profs[0]["patient"]["name"].lower()).strip("-") if one else "all-patients"
    r = HttpResponse(pdf, content_type="application/pdf")
    r["Content-Disposition"] = f'attachment; filename="clinique-{who}-{stamp}.pdf"'
    r["Cache-Control"] = "no-store"
    return r
