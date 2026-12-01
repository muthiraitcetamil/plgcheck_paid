import csv
import logging
import secrets as pysecrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout, update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm, PasswordResetForm
from django.core.paginator import Paginator
from django.db.models import Avg, Count, ExpressionWrapper, F, Q, Sum, DurationField
from django.db.models.functions import TruncDate
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.emails import send_welcome
from checker.models import ApiUsage, AuditLog, Payment, Submission, SystemSettings
from checker import email_backend
from checker.services import fx, gate, payments as pay_svc, queue, serper
from checker.tasks import scan_submission
from .forms import AddUserForm, AdminLoginForm, section_form

logger = logging.getLogger(__name__)
User = get_user_model()
S = Submission.Status


def audit(request, action, detail=""):
    AuditLog.objects.create(actor=request.user, action=action[:120], detail=detail[:400])


# ============================================================ auth
def admin_login(request):
    if request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser):
        return redirect("ap_dashboard")
    form = AdminLoginForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        audit(request, "Admin login")
        nxt = request.GET.get("next", "")
        if nxt.startswith("/admin-portal/") and url_has_allowed_host_and_scheme(nxt, {request.get_host()}):
            return redirect(nxt)
        return redirect("ap_dashboard")
    return render(request, "adminportal/login.html", {"form": form})


@require_POST
def admin_logout(request):
    logout(request)
    return redirect("ap_login")


# ============================================================ dashboard
def _series(days=7):
    today = timezone.localdate()
    day_list = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
    q = Submission.objects.filter(created_at__date__gte=day_list[0]).annotate(d=TruncDate("created_at"))
    completed = {r["d"]: r["n"] for r in q.filter(status=S.COMPLETED).values("d").annotate(n=Count("id"))}
    queued = {r["d"]: r["n"] for r in q.values("d").annotate(n=Count("id"))}
    return day_list, [queued.get(d, 0) for d in day_list], [completed.get(d, 0) for d in day_list]


def _points(values, top, w=560, h=150, left=40, base=170):
    if len(values) < 2:
        return ""
    step = w / (len(values) - 1)
    return " ".join(f"{left + i * step:.1f},{base - (v / top) * h:.1f}" for i, v in enumerate(values))


def dashboard(request):
    cfg = SystemSettings.load()
    counts = {r["status"]: r["n"] for r in Submission.objects.values("status").annotate(n=Count("id"))}
    days, submitted, completed = _series(7)
    top = max(submitted + completed + [1])
    total_docs = Submission.objects.count()
    active_users = User.objects.filter(is_staff=False, submissions__isnull=False).distinct().count()
    total_queries = ApiUsage.objects.aggregate(t=Sum("queries"))["t"] or 0
    avg_seconds = Submission.objects.filter(status=S.COMPLETED, started_at__isnull=False).annotate(
        dur=ExpressionWrapper(F("completed_at") - F("started_at"), output_field=DurationField())
    ).aggregate(a=Avg("dur"))["a"]
    top_users = (User.objects.filter(is_staff=False).annotate(n=Count("submissions"),
                today=Count("submissions", filter=Q(submissions__created_at__date=timezone.localdate())))
                .filter(n__gt=0).order_by("-n")[:5])
    warnings = []
    waiting = Submission.objects.filter(status=S.QUEUED, needs_key=True).count()
    if not cfg.serper_api_key:
        warnings.append((f"Serper API key is not set. {waiting} document(s) are waiting and will start automatically "
                         "as soon as you save a key." if waiting else
                         "Serper API key is not set. New documents will wait in the queue until you add one.", "system"))
    elif waiting:
        warnings.append((f"{waiting} document(s) are waiting because the API key was rejected or out of credits. "
                         "Save a working key and they start automatically.", "system"))
    if cfg.email_last_error:
        warnings.append(("The last email could not be sent: " + cfg.email_last_error, "system"))
    if not email_backend.is_configured():
        warnings.append(("Email is not set up, so signup and password-reset emails are NOT being sent.", "system"))
    if not cfg.system_enabled:
        warnings.append(("Scanning is currently DISABLED for all students.", "system"))
    return render(request, "adminportal/dashboard.html", {
        "nav": "dashboard", "total_docs": total_docs, "active_users": active_users,
        "total_queries": total_queries, "avg_seconds": avg_seconds.total_seconds() if avg_seconds else None,
        "counts": counts, "chart_sub": _points(submitted, top), "chart_comp": _points(completed, top),
        "chart_top": top, "chart_days": [d.strftime("%d %b") for d in days],
        "top_users": top_users, "warnings": warnings, "system_enabled": cfg.system_enabled,
        "quota": cfg.daily_quota_per_user,
    })


# ============================================================ documents
def documents(request):
    qs = Submission.objects.select_related("user")
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if q:
        cond = Q(title__icontains=q) | Q(user__username__icontains=q) | Q(user__full_name__icontains=q)
        if q.isdigit():
            cond |= Q(pk=int(q))
        qs = qs.filter(cond)
    if status:
        qs = qs.filter(status=status)
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "adminportal/documents.html",
                  {"nav": "documents", "page": page, "q": q, "status": status, "statuses": S.choices})


def document(request, pk):
    sub = get_object_or_404(Submission.objects.select_related("user", "parent"), pk=pk)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "rescan":
            try:
                gate.unlock_scan(sub, "admin_rescan", full=True)
                audit(request, f"Re-run scan #{sub.pk}")
                messages.success(request, "Scan re-queued.")
            except PermissionError as exc:
                messages.error(request, str(exc))
        elif action == "set_fee":
            try:
                amount = Decimal(request.POST.get("amount", "")).quantize(Decimal("0.01"))
                if amount < 0:
                    raise InvalidOperation
            except InvalidOperation:
                messages.error(request, "Enter a valid amount (0 for a free check).")
                return redirect("ap_document", pk=pk)
            if sub.status != S.PAYMENT:
                messages.error(request, "The fee can only be changed while the document is waiting for payment.")
            else:
                old = sub.fee_inr
                sub.fee_inr, sub.fee_overridden = amount, True
                sub.save(update_fields=["fee_inr", "fee_overridden"])
                audit(request, f"Fee override on #{sub.pk}", f"\u20b9{old} -> \u20b9{amount}. {request.POST.get('note', '')}")
                if amount == 0:
                    sub.is_free = False
                    gate.unlock_scan(sub, "admin_free")
                    messages.success(request, "Approved as FREE. The check has started.")
                else:
                    messages.success(request, f"Fee set to \u20b9{amount}.")
        return redirect("ap_document", pk=pk)
    return render(request, "adminportal/document.html", {
        "nav": "documents", "s": sub, "badge": sub.badge(), "chips": sub.chips(), "delta": sub.delta_note(),
        "matches": sub.matches.count(), "revisions": sub.revisions.all(), "scan_seconds": sub.scan_seconds(),
        "payments": sub.payments.all(), "bd": sub.fee_breakdown})


def document_download(request, pk):
    sub = get_object_or_404(Submission, pk=pk)
    if not sub.file:
        raise Http404
    return FileResponse(sub.file.open("rb"), as_attachment=True, filename=sub.original_filename or "document")


# ============================================================ students
def students(request):
    qs = User.objects.filter(is_staff=False).annotate(n_docs=Count("submissions", distinct=True))
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(email__icontains=q) | Q(full_name__icontains=q))
    page = Paginator(qs.order_by("-date_joined"), 25).get_page(request.GET.get("page"))
    return render(request, "adminportal/students.html", {"nav": "students", "page": page, "q": q})


def student_add(request):
    form = AddUserForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        raw_password = form.cleaned_data["password"] or pysecrets.token_urlsafe(9)
        user = form.save(commit=False)
        user.set_password(raw_password)
        user.save()
        send_welcome(user, raw_password, created_by_admin=True)
        audit(request, f"Created student account {user.username}")
        messages.success(request, f"Account created for {user.username}. Login details were emailed.")
        return redirect("ap_students")
    return render(request, "adminportal/student_add.html", {"nav": "students", "form": form})


def student(request, pk):
    u = get_object_or_404(User, pk=pk, is_staff=False)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "toggle_active":
            u.is_active = not u.is_active
            u.save(update_fields=["is_active"])
            audit(request, f"{'Activated' if u.is_active else 'Deactivated'} student {u.username}")
            messages.success(request, "Account updated.")
        elif action == "delete_user":
            username, n_docs = u.username, u.submissions.count()
            for sub in u.submissions.all():
                if sub.file:
                    sub.file.delete(save=False)      # remove the uploaded file from disk too
            u.delete()                                # also removes their documents, matches and scan history
            audit(request, f"Deleted student {username}", f"{n_docs} document(s) removed")
            messages.success(request, f"Student {username} and {n_docs} document(s) were deleted.")
            return redirect("ap_students")
        elif action == "temp_password":
            # For when e-mail can't be sent (blocked network): the admin hands the student a new password.
            pw = pysecrets.token_urlsafe(9)
            u.set_password(pw)
            u.save(update_fields=["password"])
            audit(request, f"Set temporary password for {u.username}")
            messages.success(request, f"Temporary password for {u.username}: {pw}   (shown only once - give it to the "
                                      "student and ask them to change it under Settings)")
        elif action == "reset_password":
            form = PasswordResetForm({"email": u.email})
            if form.is_valid():
                form.save(request=request, use_https=request.is_secure(),
                          email_template_name="registration/password_reset_email.txt",
                          subject_template_name="registration/password_reset_subject.txt")
                audit(request, f"Sent password reset to {u.username}")
                messages.success(request, "Password reset email sent.")
        return redirect("ap_student", pk=pk)
    subs = u.submissions.all()
    return render(request, "adminportal/student.html", {
        "nav": "students", "u": u, "subs": subs,
        "today_count": subs.filter(created_at__date=timezone.localdate()).count(),
        "quota": SystemSettings.load().daily_quota_per_user})


# ============================================================ settings
SECTIONS = {
    "payments": {"title": "Payments & Pricing", "groups": [
        ("Paid mode", ["payments_enabled"]),
        ("Free scans (above these limits the student pays)", ["free_max_pages", "free_max_words", "free_scans_per_day"]),
        ("Price", ["base_fee_inr", "price_per_page_inr", "min_price_inr", "max_price_inr",
                   "revision_discount_percent", "revision_min_overlap_percent"]),
        ("Razorpay", ["razorpay_enabled", "razorpay_key_id", "razorpay_key_secret", "razorpay_webhook_secret"]),
        ("Cashfree", ["cashfree_enabled", "cashfree_test_mode", "cashfree_app_id", "cashfree_secret"]),
        ("PayU", ["payu_enabled", "payu_test_mode", "payu_key", "payu_salt"]),
        ("Checkout order", ["gateway_order"]),
        ("Backup UPI", ["upi_enabled", "upi_payee_name", "upi_id"])]},
    "system": {"title": "System Settings", "groups": [
        ("System Controls", ["system_enabled", "maintenance_message", "daily_quota_per_user",
                             "max_words_per_scan", "max_pages_per_scan", "max_queries_per_scan"]),
        ("Serper API Management", ["serper_api_key", "usd_rate_auto", "usd_to_inr", "cost_per_query_usd"]),
        ("Email (signup, password reset, report-ready mails)",
         ["email_host_user", "email_host_password", "email_host", "email_port"])]},
}
# "engine" (default exclusion-rule toggles) is intentionally not exposed as an admin page.
# The underlying SystemSettings fields keep their sensible defaults (bibliography/quotes
# included, short matches excluded, 10-word minimum) and still drive the upload form's
# pre-filled toggles — there's just no UI to change them.
SECRET_NAMES = {"serper_api_key", "email_host_password", "razorpay_key_secret", "razorpay_webhook_secret",
                "cashfree_secret", "payu_salt"}
HINTS = {
    "Razorpay": "Webhook URL: {site}/webhooks/razorpay/ \u2014 events payment.captured and order.paid. Put the same webhook secret here.",
    "Cashfree": "Webhook URL: {site}/webhooks/cashfree/ \u2014 event PAYMENT_SUCCESS_WEBHOOK. Use sandbox keys while test mode is on.",
    "PayU": "Return / webhook URL: {site}/pay/payu/return/ (set as success and failure URL) and {site}/webhooks/payu/. Use test keys while test mode is on.",
}


def settings_page(request, section):
    conf = SECTIONS.get(section)
    if not conf:
        raise Http404
    names = [n for _, fields in conf["groups"] for n in fields]
    secrets_ = [n for n in names if n in SECRET_NAMES]
    cfg = fx.ensure_fresh() if section == "system" else SystemSettings.load()
    Form = section_form(names, secrets_)
    form = Form(request.POST or None, instance=cfg)
    if request.method == "POST" and form.is_valid():
        form.save()
        changed = [c for c in form.changed_data if c not in SECRET_NAMES]
        secret_changed = [n for n in secrets_ if form.cleaned_data.get(n)]
        audit(request, f"Updated {conf['title']}", ", ".join(changed + [f"{n} (secret)" for n in secret_changed]))
        messages.success(request, "Saved. Background workers use the new values on their next scan \u2014 no restart needed.")
        if "serper_api_key" in secret_changed:
            started = queue.start_waiting()
            if started:
                messages.success(request, f"{started} waiting document(s) were started automatically. "
                                          "You do not need to re-run them.")
        return redirect("ap_settings", section=section)
    from django.conf import settings as dj
    groups = [(legend, [form[n] for n in fields], HINTS.get(legend, "").replace("{site}", dj.SITE_URL.rstrip("/")))
              for legend, fields in conf["groups"]]
    ctx = {"nav": f"set_{section}", "section": section, "title": conf["title"], "form": form, "groups": groups, "cfg": cfg,
           "secrets_set": [n for n in secrets_ if getattr(cfg, n)],
           "secret_labels": SECRET_LABELS_UI}
    if section == "system":
        month = timezone.localdate().replace(day=1)
        usage = ApiUsage.objects.filter(created_at__date__gte=month).aggregate(q=Sum("queries"), c=Sum("cost_inr"))
        ctx.update(month_queries=usage["q"] or 0, month_cost=usage["c"] or 0)
    return render(request, "adminportal/settings.html", ctx)


SECRET_LABELS_UI = {"serper_api_key": "Serper API key", "email_host_password": "email passcode",
                    "razorpay_key_secret": "Razorpay key secret", "razorpay_webhook_secret": "Razorpay webhook secret",
                    "cashfree_secret": "Cashfree secret key", "payu_salt": "PayU salt"}


@require_POST
def fx_refresh(request):
    result = fx.refresh_now()
    audit(request, "Refreshed USD rate", result["message"])
    return JsonResponse(result)


@require_POST
def secret_remove(request, name):
    """Delete a stored secret (Serper key / email passcode) from the database."""
    if name not in SECRET_LABELS_UI:
        raise Http404
    cfg = SystemSettings.load()
    setattr(cfg, name, "")
    cfg.save()
    audit(request, f"Removed saved {SECRET_LABELS_UI[name]}")
    messages.success(request, f"The saved {SECRET_LABELS_UI[name]} was removed.")
    return redirect("ap_settings", section="system")


@require_POST
def email_test(request):
    cfg = SystemSettings.load()
    user, pwd, host, port = email_backend.current_config()
    user = (request.POST.get("user") or user).strip()
    pwd = request.POST.get("password") or pwd
    host = (request.POST.get("host") or host).strip()
    try:
        port = int(request.POST.get("port") or port)
    except ValueError:
        pass
    to = (request.POST.get("to") or request.user.email or user).strip()
    result = email_backend.send_test(to, user, pwd, host, port)
    audit(request, "Email test", "OK" if result["ok"] else result["message"])
    return JsonResponse(result)


@require_POST
def serper_test(request):
    key = (request.POST.get("key") or "").strip() or SystemSettings.load().serper_api_key
    result = serper.test_key(key)
    audit(request, "Serper key test", "OK" if result.get("ok") else result.get("message", "failed"))
    return JsonResponse(result)


# ============================================================ analytics
def analytics(request):
    fx.ensure_fresh()
    today_q = ApiUsage.objects.filter(created_at__date=timezone.localdate()).aggregate(q=Sum("queries"))["q"] or 0
    month_start = timezone.localdate().replace(day=1)
    month_q = ApiUsage.objects.filter(created_at__date__gte=month_start).aggregate(q=Sum("queries"))["q"] or 0
    days, submitted, completed = _series(14)
    top = max(submitted + [1])
    rows = [{"d": d, "n": n} for d, n in zip(days, submitted)]

    lang_counts = {r["language"]: r["n"] for r in Submission.objects.values("language").annotate(n=Count("id"))}
    tamil = lang_counts.get("Tamil", 0)
    english = lang_counts.get("English", 0)
    mixed = lang_counts.get("Tamil + English", 0) + lang_counts.get("Unknown", 0)
    total_lang = max(tamil + english + mixed, 1)
    return render(request, "adminportal/analytics.html", {
        "nav": "analytics", "today_q": today_q, "month_q": month_q, "chart": _points(submitted, top),
        "chart_top": top, "rows": rows,
        "tamil_pct": round(tamil / total_lang * 100), "english_pct": round(english / total_lang * 100),
        "mixed_pct": round(mixed / total_lang * 100),
        "tamil_dash": round(tamil / total_lang * 339.29, 1), "english_dash": round(english / total_lang * 339.29, 1),
    })


# ============================================================ reports (CSV)
def report_download(request, kind):
    resp = HttpResponse(content_type="text/csv")
    w = csv.writer(resp)
    if kind == "daily-scans":
        day = request.GET.get("date") or timezone.localdate().isoformat()
        resp["Content-Disposition"] = f'attachment; filename="daily-scans-{day}.csv"'
        w.writerow(["ID", "Student", "Title", "Status", "Similarity %", "Words", "Pages", "Submitted"])
        for s in Submission.objects.filter(created_at__date=day).select_related("user"):
            w.writerow([s.pk, s.user.username, s.title, s.get_status_display(),
                       s.similarity_percent if s.similarity_percent is not None else "", s.word_count,
                       s.page_count, timezone.localtime(s.created_at).strftime("%Y-%m-%d %H:%M")])
    elif kind == "user-activity":
        resp["Content-Disposition"] = 'attachment; filename="user-activity.csv"'
        w.writerow(["Username", "Email", "Affiliation", "Total scans", "Last scan"])
        for u in User.objects.filter(is_staff=False).annotate(n=Count("submissions")):
            last = u.submissions.order_by("-created_at").first()
            w.writerow([u.username, u.email, u.get_affiliation_display(), u.n,
                       timezone.localtime(last.created_at).strftime("%Y-%m-%d %H:%M") if last else ""])
    elif kind == "api-usage":
        resp["Content-Disposition"] = 'attachment; filename="api-usage.csv"'
        w.writerow(["Date", "Queries", "Cost (USD)", "Cost (INR)"])
        for r in ApiUsage.objects.values("created_at__date").annotate(
                q=Sum("queries"), cu=Sum("cost_usd"), ci=Sum("cost_inr")).order_by("created_at__date"):
            w.writerow([r["created_at__date"], r["q"], r["cu"], r["ci"]])
    elif kind == "payments":
        resp["Content-Disposition"] = 'attachment; filename="payments.csv"'
        w.writerow(["Receipt", "Date", "Student", "Document", "Method", "Amount (INR)", "Status", "Reference"])
        for pm in Payment.objects.select_related("submission", "submission__user"):
            w.writerow([pm.receipt_no, timezone.localtime(pm.created_at).strftime("%Y-%m-%d %H:%M"),
                        pm.submission.user.username, pm.submission.title, pm.get_gateway_display(), pm.amount_inr,
                        pm.get_status_display(), pm.utr or pm.gateway_payment_id or pm.order_id])
    elif kind == "system-log":
        resp["Content-Disposition"] = 'attachment; filename="system-log.csv"'
        w.writerow(["Date", "Actor", "Action", "Detail"])
        for a in AuditLog.objects.select_related("actor")[:2000]:
            w.writerow([timezone.localtime(a.created_at).strftime("%Y-%m-%d %H:%M"),
                       a.actor.username if a.actor else "system", a.action, a.detail])
    else:
        raise Http404
    audit(request, f"Downloaded report: {kind}")
    return resp


LOGS_LIMIT = 1000


def payments_list(request):
    tab = request.GET.get("tab", "upi")
    qs = Payment.objects.select_related("submission", "submission__user")
    if tab == "upi":
        qs = qs.filter(gateway="upi", status=Payment.Status.PENDING).order_by("created_at")
    elif tab in ("razorpay", "cashfree", "payu"):
        qs = qs.filter(gateway=tab)
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "adminportal/payments.html", {"nav": "payments", "page": page, "tab": tab})


@require_POST
def payment_approve(request, pk):
    pay = get_object_or_404(Payment, pk=pk, gateway="upi")
    try:
        pay_svc.approve_upi(pay, request.user)
        audit(request, f"Approved UPI payment {pay.receipt_no}", f"Doc #{pay.submission_id}, \u20b9{pay.amount_inr}, UTR {pay.utr}")
        messages.success(request, f"Payment approved \u2014 the check for \u201c{pay.submission.title}\u201d has started.")
    except pay_svc.PaymentError as exc:
        messages.error(request, str(exc))
    return redirect("/admin-portal/payments/?tab=upi")


@require_POST
def payment_reject(request, pk):
    pay = get_object_or_404(Payment, pk=pk, gateway="upi")
    reason = (request.POST.get("reason") or "").strip()
    if not reason:
        messages.error(request, "Give the student a reason for the rejection.")
        return redirect("/admin-portal/payments/?tab=upi")
    try:
        pay_svc.reject_upi(pay, request.user, reason[:300])
        audit(request, f"Rejected UPI payment {pay.receipt_no}", f"Doc #{pay.submission_id}: {reason}")
        messages.success(request, "Payment rejected. The student was emailed and can submit new proof.")
    except pay_svc.PaymentError as exc:
        messages.error(request, str(exc))
    return redirect("/admin-portal/payments/?tab=upi")


@require_POST
def payment_refund(request, pk):
    pay = get_object_or_404(Payment, pk=pk)
    try:
        pay_svc.refund(pay, request.user, (request.POST.get("note") or "").strip())
        audit(request, f"Marked {pay.receipt_no} as refunded", f"\u20b9{pay.amount_inr}. {pay.note}")
        messages.success(request, "Marked as refunded. Remember to send the money back through the gateway / UPI.")
    except pay_svc.PaymentError as exc:
        messages.error(request, str(exc))
    nxt = request.POST.get("next", "")
    return redirect("/admin-portal/payments/" + nxt if nxt.startswith("?") else "/admin-portal/payments/?tab=all")


def payment_proof(request, pk):
    pay = get_object_or_404(Payment, pk=pk)
    if not pay.proof:
        raise Http404
    return FileResponse(pay.proof.open("rb"))


def _money_days(days):
    today = timezone.localdate()
    day_list = [today - timedelta(days=i) for i in range(days)]
    rev = {r["d"]: r["t"] for r in Payment.objects.filter(status=Payment.Status.PAID, paid_at__date__gte=day_list[-1])
           .annotate(d=TruncDate("paid_at")).values("d").annotate(t=Sum("amount_inr"))}
    cost = {r["d"]: r["t"] for r in ApiUsage.objects.filter(created_at__date__gte=day_list[-1])
            .annotate(d=TruncDate("created_at")).values("d").annotate(t=Sum("cost_inr"))}
    return [{"d": d, "rev": rev.get(d, Decimal(0)), "cost": cost.get(d, Decimal(0)),
             "net": rev.get(d, Decimal(0)) - cost.get(d, Decimal(0))} for d in day_list]


def revenue(request):
    paid = Payment.objects.filter(status=Payment.Status.PAID)
    collected = paid.aggregate(t=Sum("amount_inr"))["t"] or Decimal(0)
    refunded = Payment.objects.filter(status=Payment.Status.REFUNDED).aggregate(t=Sum("amount_inr"))["t"] or Decimal(0)
    usage = ApiUsage.objects.aggregate(q=Sum("queries"), c=Sum("cost_inr"))
    cost = usage["c"] or Decimal(0)
    by_gw = [{"label": dict(Payment.Gateway.choices)[r["gateway"]], "total": r["t"], "n": r["n"]}
             for r in paid.values("gateway").annotate(t=Sum("amount_inr"), n=Count("id"))]
    return render(request, "adminportal/revenue.html", {
        "nav": "revenue", "collected": collected, "refunded": refunded, "cost": cost, "queries": usage["q"] or 0,
        "profit": collected - cost, "by_gw": by_gw, "days": _money_days(30),
        "paid_scans": Submission.objects.filter(scan_unlocked=True, fee_inr__gt=0).count(),
        "free_scans": Submission.objects.filter(scan_unlocked=True, fee_inr=0).count(),
        "pending_upi": Payment.objects.filter(gateway="upi", status=Payment.Status.PENDING).count()})


def logs(request):
    qs = AuditLog.objects.select_related("actor")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(action__icontains=q) | Q(detail__icontains=q) | Q(actor__username__icontains=q))
    total = qs.count()
    rows = list(qs[:LOGS_LIMIT])   # everything on one page, capped so a huge log table can't hang the request
    return render(request, "adminportal/logs.html",
                  {"nav": "logs", "rows": rows, "total": total, "shown": len(rows), "q": q})


def reports_page(request):
    return render(request, "adminportal/reports.html", {"nav": "reports", "today": timezone.localdate().isoformat()})


def change_password(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        audit(request, "Changed own password")
        messages.success(request, "Password changed.")
        return redirect("ap_password")
    return render(request, "adminportal/password.html", {"nav": "password", "form": form})
