"""Starting, confirming, approving and refunding payments. Every path that succeeds ends in gate.unlock_scan()."""
import logging
from decimal import Decimal
from urllib.parse import quote

from django.db import transaction
from django.utils import timezone

from accounts.emails import send_payment_confirmed, send_payment_rejected
from checker.models import Payment, Submission, SystemSettings
from . import gate, gateways
from .gateways.common import GatewayError

logger = logging.getLogger(__name__)
S = Submission.Status
P = Payment.Status


class PaymentError(Exception):
    """A message that is safe to show to the student / admin."""


def _test_mode(gateway, cfg):
    if gateway == "razorpay":
        return cfg.razorpay_key_id.startswith("rzp_test_")
    return cfg.cashfree_test_mode if gateway == "cashfree" else cfg.payu_test_mode


# ------------------------------------------------------------------ online gateways
def start_checkout(sub, gateway, user, cfg):
    """Create the payment at the gateway. Returns (payment, instructions for the browser)."""
    if sub.status != S.PAYMENT:
        raise PaymentError("This document is not waiting for payment.")
    if gateway not in gateways.available(cfg):
        raise GatewayError("This payment method is not available right now. Please choose another.")
    pay = Payment.objects.create(submission=sub, gateway=gateway, amount_inr=sub.fee_inr, test_mode=_test_mode(gateway, cfg))
    try:
        return pay, gateways.get(gateway).create_checkout(pay, cfg, user)
    except GatewayError as exc:
        pay.status, pay.note = P.FAILED, str(exc)[:300]
        pay.save(update_fields=["status", "note"])
        raise
    except Exception:  # noqa
        logger.exception("Gateway %s failed while starting a payment", gateway)
        pay.status, pay.note = P.FAILED, "Unexpected error while starting the payment"
        pay.save(update_fields=["status", "note"])
        raise GatewayError("The payment could not be started. Please choose another way to pay.")


def mark_paid(pay, gateway_payment_id="", amount=None, reason="gateway", admin=None):
    """Idempotent. A wrong amount is refused. Returns True when this call recorded the payment."""
    with transaction.atomic():
        pay = Payment.objects.select_for_update().select_related("submission").get(pk=pay.pk)
        if pay.status == P.PAID:
            return False
        if amount is not None and Decimal(amount) != pay.amount_inr:
            pay.status, pay.note = P.FAILED, f"Amount mismatch (gateway reported {amount})"
            pay.save(update_fields=["status", "note"])
            logger.error("Payment %s amount mismatch: expected %s, got %s", pay.pk, pay.amount_inr, amount)
            return False
        pay.status, pay.paid_at = P.PAID, timezone.now()
        if gateway_payment_id:
            pay.gateway_payment_id = gateway_payment_id
        if admin:
            pay.reviewed_by = admin
        sub = pay.submission
        if sub.status in (S.PAYMENT, S.VERIFICATION) and not sub.scan_unlocked:
            pay.save()
            gate.unlock_scan(sub, reason)
        else:
            pay.note = "Duplicate payment - this document was already paid for. Refund due."
            pay.save()
    send_payment_confirmed(pay)
    return True


def handle_return(pay, data):
    """The student's browser came back from the gateway. Only a signature / the gateway's own API can confirm."""
    cfg = SystemSettings.load()
    ok, gateway_payment_id, amount = gateways.get(pay.gateway).verify_return(pay, data, cfg)
    if ok:
        mark_paid(pay, gateway_payment_id, amount)
    return ok


def handle_webhook(gateway, body, headers):
    """The gateway's server called us. Returns "ok", "ignored" or "unknown"; a bad signature raises GatewayError."""
    cfg = SystemSettings.load()
    event = gateways.get(gateway).parse_webhook(body, headers, cfg)
    if event is None:
        return "ignored"
    pay = Payment.objects.filter(gateway=gateway, order_id=event["order_id"]).first()
    if pay is None:
        return "unknown"
    mark_paid(pay, event["gateway_payment_id"], event["amount"])
    return "ok"


# ------------------------------------------------------------------ backup UPI
def upi_available(cfg):
    return bool(cfg.upi_enabled and cfg.upi_id)


def upi_link(sub, cfg):
    return (f"upi://pay?pa={quote(cfg.upi_id)}&pn={quote(cfg.upi_payee_name or 'PlagCheck')}"
            f"&am={sub.fee_inr:.2f}&cu=INR&tn={quote('Scan ' + str(sub.pk))}")


def submit_upi_proof(sub, utr, proof_file):
    if sub.status != S.PAYMENT:
        raise PaymentError("This document is not waiting for payment.")
    if Payment.objects.filter(utr=utr).exclude(status=P.REJECTED).exists():
        raise PaymentError("This UTR / reference number has already been used.")
    pay = Payment(submission=sub, gateway=Payment.Gateway.UPI, amount_inr=sub.fee_inr, utr=utr, status=P.PENDING)
    pay.proof.save(proof_file.name, proof_file, save=False)
    pay.save()
    sub.status, sub.payment_note = S.VERIFICATION, ""
    sub.save(update_fields=["status", "payment_note"])
    return pay


def approve_upi(pay, admin):
    with transaction.atomic():
        pay = Payment.objects.select_for_update().select_related("submission").get(pk=pay.pk)
        if pay.status != P.PENDING:
            raise PaymentError("This payment was already reviewed.")
    mark_paid(pay, reason="admin_upi_approval", admin=admin)
    return pay


def reject_upi(pay, admin, reason):
    with transaction.atomic():
        pay = Payment.objects.select_for_update().select_related("submission").get(pk=pay.pk)
        if pay.status != P.PENDING:
            raise PaymentError("This payment was already reviewed.")
        pay.status, pay.reviewed_by, pay.note = P.REJECTED, admin, reason
        pay.save(update_fields=["status", "reviewed_by", "note"])
        sub = pay.submission
        if sub.status == S.VERIFICATION:
            sub.status, sub.payment_note = S.PAYMENT, reason
            sub.save(update_fields=["status", "payment_note"])
    send_payment_rejected(sub, reason)
    return pay


def refund(pay, admin, note):
    """Records that the money was given back (done by hand at the gateway / by UPI). Does not call the gateway."""
    if pay.status != P.PAID:
        raise PaymentError("Only a paid payment can be marked as refunded.")
    pay.status, pay.refunded_at, pay.reviewed_by = P.REFUNDED, timezone.now(), admin
    pay.note = (note or "Refunded")[:300]
    pay.save(update_fields=["status", "refunded_at", "reviewed_by", "note"])
    return pay
