import io
import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth import update_session_auth_hash
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .forms import ProfileForm, UploadForm, UpiProofForm
from .models import Payment, Submission, SystemSettings
from .services import gate, gateways, intake, payments as pay_svc, report
from .services.gateways.common import GatewayError
from .services.quota import QuotaExceeded, free_today_count, today_count

logger = logging.getLogger(__name__)
S = Submission.Status

# Fixed scan rules. Students no longer choose these; change the values here to change every scan.
INCLUDE_BIBLIOGRAPHY = True   # True = the references / bibliography list is checked too, False = it is ignored
INCLUDE_QUOTES = True         # True = text inside quotation marks is checked too, False = it is ignored
MIN_MATCH_WORDS = 4          # a copied passage shorter than this many words is not counted


def _owned(request, pk):
    return get_object_or_404(Submission, pk=pk, user=request.user)


@login_required
def dashboard(request):
    cfg = SystemSettings.load()
    used = today_count(request.user)
    subs = request.user.submissions.all()
    return render(request, "checker/dashboard.html", {
        "nav": "dashboard", "subs": subs[:10], "total": subs.count(), "used": used, "quota": cfg.daily_quota_per_user,
        "remaining": max(cfg.daily_quota_per_user - used, 0), "system_enabled": cfg.system_enabled,
        "paid_mode": cfg.payments_enabled, "free_left": max(cfg.free_scans_per_day - free_today_count(request.user), 0),
        "cfg": cfg,
    })


@login_required
def history(request):
    qs = request.user.submissions.all()
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if q:
        qs = qs.filter(title__icontains=q)
    if status:
        qs = qs.filter(status=status)
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(request, "checker/history.html",
                  {"nav": "history", "page": page, "q": q, "status": status, "statuses": S.choices})


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile updated.")
        return redirect("profile")
    return render(request, "checker/profile.html", {"nav": "profile", "form": form})


@login_required
def account_password(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        messages.success(request, "Password changed.")
        return redirect("account_password")
    return render(request, "checker/account_password.html", {"nav": "settings", "form": form})


@login_required
def upload(request, parent_id=None):
    parent = None
    if parent_id:
        parent = get_object_or_404(Submission, pk=parent_id, user=request.user, status=S.COMPLETED)
    cfg = SystemSettings.load()
    form = UploadForm(request.POST or None, request.FILES or None)

    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            sub = intake.create_submission(
                request.user, d["title"], d.get("file"), d.get("text"),
                include_bibliography=INCLUDE_BIBLIOGRAPHY, include_quotes=INCLUDE_QUOTES,
                exclude_short_matches=True, min_match_words=MIN_MATCH_WORDS,
                parent=parent)
        except QuotaExceeded as exc:
            return render(request, "checker/quota_exceeded.html", {"exc": exc})
        except intake.IntakeError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request, f"Received: {sub.word_count:,} words \u00b7 {sub.page_count} page(s) \u00b7 {sub.language} \u00b7 "
                         f"{sub.file_size / 1024:.0f} KB \u00b7 {timezone.localtime(sub.created_at):%d %b %Y %H:%M}. "
                         + (f"Your fee is \u20b9{sub.fee_inr:.2f}. Pay to start the check." if sub.status == S.PAYMENT
                            else "Your check has been queued."))
            return redirect("detail", pk=sub.pk)
    return render(request, "checker/upload.html", {
        "nav": "upload", "form": form, "parent": parent, "cfg": cfg, "paid_mode": cfg.payments_enabled,
        "free_left": max(cfg.free_scans_per_day - free_today_count(request.user), 0),
        "remaining": max(cfg.daily_quota_per_user - today_count(request.user), 0)})


@login_required
def detail(request, pk):
    sub = _owned(request, pk)
    ctx = {"nav": "history", "s": sub, "badge": sub.badge(), "chips": sub.chips()}
    if sub.status == S.COMPLETED:
        _k, color, label = report.band(sub.similarity_percent or 0)
        ctx.update(highlighted=report.render_highlighted(sub), sources=report.source_table(sub),
                   band_color=color, band_label=label)
    return render(request, "checker/detail.html", ctx)


@login_required
def status_json(request, pk):
    sub = _owned(request, pk)
    return JsonResponse({"status": sub.status, "progress": sub.progress})


@login_required
def download_original(request, pk):
    sub = _owned(request, pk)
    if not sub.file:
        raise Http404
    return FileResponse(sub.file.open("rb"), as_attachment=True, filename=sub.original_filename or "document")


@login_required
def report_pdf(request, pk):
    sub = _owned(request, pk)
    if sub.status != S.COMPLETED:
        raise Http404
    try:
        pdf_bytes = report.build_pdf(sub)
    except Exception:  # noqa - e.g. WeasyPrint/Pango isn't installed on this host
        logger.exception("PDF report generation failed for submission %s", sub.pk)
        messages.error(request, "The PDF report isn't available on this server right now. "
                                "You can still view the full highlighted result and matched sources below.")
        return redirect("detail", pk=sub.pk)
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="plagiarism-report-{sub.pk}.pdf"'
    return resp


def verify_public(request, token):
    sub = get_object_or_404(Submission, verify_token=token, status=S.COMPLETED)
    return render(request, "checker/verify.html",
                  {"s": sub, "cert_id": f"TPC-{sub.pk:06d}-{sub.verify_token.hex[:8].upper()}"})


# ============================================================ payments (student side)
@login_required
def checkout(request, pk):
    sub = get_object_or_404(Submission, pk=pk, user=request.user)
    if sub.status not in (S.PAYMENT, S.VERIFICATION):
        return redirect("detail", pk=pk)
    cfg = SystemSettings.load()
    names = [(g, gateways.LABELS[g]) for g in gateways.available(cfg)]
    upi_ok = pay_svc.upi_available(cfg)
    return render(request, "checker/checkout.html", {
        "nav": "history", "s": sub, "gateways": names, "upi_ok": upi_ok,
        "upi_id": cfg.upi_id if upi_ok else "", "upi_name": cfg.upi_payee_name,
        "upi_link": pay_svc.upi_link(sub, cfg) if upi_ok else "",
        "proof_form": UpiProofForm(), "pending": sub.payments.filter(status=Payment.Status.PENDING).first()})


@login_required
@require_POST
def pay_start(request, pk, gateway):
    sub = get_object_or_404(Submission, pk=pk, user=request.user, status=S.PAYMENT)
    try:
        _pay, instructions = pay_svc.start_checkout(sub, gateway, request.user, SystemSettings.load())
    except (GatewayError, pay_svc.PaymentError) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    return JsonResponse({"ok": True, **instructions})


@login_required
@require_POST
def razorpay_verify(request):
    try:
        data = json.loads(request.body)
        pay = get_object_or_404(Payment, gateway="razorpay", order_id=data.get("razorpay_order_id", ""),
                                submission__user=request.user)
    except (ValueError, Http404):
        return JsonResponse({"ok": False}, status=400)
    return JsonResponse({"ok": pay_svc.handle_return(pay, data), "url": f"/submission/{pay.submission_id}/"})


@login_required
def cashfree_return(request):
    pay = Payment.objects.filter(gateway="cashfree", order_id=request.GET.get("order_id", ""),
                                 submission__user=request.user).first()
    if not pay:
        raise Http404
    if not pay_svc.handle_return(pay, request.GET):
        messages.error(request, "Your payment has not been confirmed yet. If money was deducted, it will be "
                                "confirmed within a few minutes; otherwise please pay again.")
    return redirect("detail", pk=pay.submission_id)


@csrf_exempt
def payu_return(request):
    """PayU posts the student's browser back here. The session cookie may not be sent (cross-site POST),
    so nothing depends on it: the signed hash PayU adds is what proves the payment."""
    if request.method != "POST":
        return redirect("dashboard")
    data = request.POST.dict()
    pay = Payment.objects.filter(gateway="payu", order_id=data.get("txnid", "")).first()
    if not pay:
        return redirect("dashboard")
    if not pay_svc.handle_return(pay, data):
        messages.error(request, "Your payment was not completed. If money was deducted, it will be confirmed "
                                "within a few minutes; otherwise please pay again.")
    return redirect("detail", pk=pay.submission_id)


@csrf_exempt
@require_POST
def gateway_webhook(request, gateway):
    """The gateway's own server reports a payment. Signature checked; duplicates are harmless."""
    if gateway not in gateways.MODULES:
        raise Http404
    try:
        result = pay_svc.handle_webhook(gateway, request.body, request.headers)
    except (GatewayError, ValueError, KeyError):
        return HttpResponse(status=400)
    return HttpResponse(result)


@login_required
@require_POST
def upi_proof(request, pk):
    sub = get_object_or_404(Submission, pk=pk, user=request.user, status=S.PAYMENT)
    if not pay_svc.upi_available(SystemSettings.load()):
        messages.error(request, "Backup UPI payment is not available.")
        return redirect("checkout", pk=pk)
    form = UpiProofForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            pay_svc.submit_upi_proof(sub, form.cleaned_data["utr"], form.cleaned_data["proof"])
            messages.success(request, "Payment proof submitted. We will verify it and start your check.")
            return redirect("detail", pk=pk)
        except pay_svc.PaymentError as exc:
            messages.error(request, str(exc))
    else:
        messages.error(request, " ".join(e for errs in form.errors.values() for e in errs))
    return redirect("checkout", pk=pk)


@login_required
def upi_qr(request, pk):
    import qrcode
    sub = get_object_or_404(Submission, pk=pk, user=request.user)
    cfg = SystemSettings.load()
    if not pay_svc.upi_available(cfg):
        raise Http404
    buf = io.BytesIO()
    qrcode.make(pay_svc.upi_link(sub, cfg)).save(buf, format="PNG")
    return HttpResponse(buf.getvalue(), content_type="image/png")


@login_required
def payments_history(request):
    pays = Payment.objects.filter(submission__user=request.user).select_related("submission")
    return render(request, "checker/payments.html", {"nav": "payments", "pays": pays})


@login_required
def receipt(request, pk):
    from django.conf import settings
    pay = get_object_or_404(Payment, pk=pk, submission__user=request.user,
                            status__in=[Payment.Status.PAID, Payment.Status.REFUNDED])
    return render(request, "checker/receipt.html", {"pay": pay, "s": pay.submission, "institution": settings.INSTITUTION_NAME})


@login_required
@require_POST
def retry(request, pk):
    """A failed scan of a document that was already paid for / free is re-run at no charge."""
    sub = get_object_or_404(Submission, pk=pk, user=request.user, status=S.FAILED, scan_unlocked=True)
    if sub.retries >= 5:
        messages.error(request, "This document has been retried several times. Please contact the administrator.")
        return redirect("detail", pk=pk)
    sub.retries += 1
    sub.save(update_fields=["retries"])
    gate.unlock_scan(sub, "retry")
    messages.success(request, "Your check was restarted. You will not be charged again.")
    return redirect("detail", pk=pk)
