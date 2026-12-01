import base64
import hashlib
import hmac
import json
import secrets
from decimal import Decimal

import requests
from django.conf import settings

from .common import GatewayError, digits, safe_equal

SANDBOX = "https://sandbox.cashfree.com/pg"
PRODUCTION = "https://api.cashfree.com/pg"
API_VERSION = "2023-08-01"


def configured(cfg):
    return bool(cfg.cashfree_app_id and cfg.cashfree_secret)


def enabled(cfg):
    return cfg.cashfree_enabled and configured(cfg)


def _base(cfg):
    return SANDBOX if cfg.cashfree_test_mode else PRODUCTION


def _headers(cfg):
    return {"x-client-id": cfg.cashfree_app_id, "x-client-secret": cfg.cashfree_secret,
            "x-api-version": API_VERSION, "Content-Type": "application/json"}


def create_checkout(payment, cfg, user):
    phone = digits(user.phone)
    if not phone:
        raise GatewayError("Cashfree needs a 10-digit phone number. Please add one under Profile, or choose another way to pay.")
    order_id = f"pc{payment.pk}_{secrets.token_hex(3)}"
    site = settings.SITE_URL.rstrip("/")
    body = {"order_id": order_id, "order_amount": float(payment.amount_inr), "order_currency": "INR",
            "customer_details": {"customer_id": f"u{user.pk}", "customer_phone": phone,
                                 "customer_email": user.email, "customer_name": user.display_name()[:50]},
            "order_meta": {"return_url": f"{site}/pay/cashfree/return/?order_id={{order_id}}",
                           "notify_url": f"{site}/webhooks/cashfree/"}}
    try:
        r = requests.post(f"{_base(cfg)}/orders", headers=_headers(cfg), json=body, timeout=15)
    except requests.RequestException:
        raise GatewayError("Cashfree could not be reached. Please choose another way to pay.")
    if r.status_code != 200 or "payment_session_id" not in r.json():
        raise GatewayError("Cashfree could not start the payment. Please choose another way to pay.")
    payment.order_id = order_id
    payment.save(update_fields=["order_id"])
    return {"type": "cashfree", "session_id": r.json()["payment_session_id"],
            "mode": "sandbox" if cfg.cashfree_test_mode else "production"}


def verify_return(payment, data, cfg):
    """The browser came back: ask Cashfree's server (not the browser) whether the order is PAID."""
    try:
        r = requests.get(f"{_base(cfg)}/orders/{payment.order_id}", headers=_headers(cfg), timeout=15)
    except requests.RequestException:
        return False, "", None
    if r.status_code != 200:
        return False, "", None
    j = r.json()
    if j.get("order_status") != "PAID":
        return False, "", None
    return True, str(j.get("cf_order_id", "")), Decimal(str(j.get("order_amount", "0")))


def parse_webhook(body, headers, cfg):
    stamp, sig = headers.get("x-webhook-timestamp", ""), headers.get("x-webhook-signature", "")
    expected = base64.b64encode(hmac.new((cfg.cashfree_secret or "").encode(), (stamp + body.decode()).encode(),
                                         hashlib.sha256).digest()).decode()
    if not cfg.cashfree_secret or not safe_equal(sig, expected):
        raise GatewayError("bad signature")
    event = json.loads(body)
    if event.get("type") != "PAYMENT_SUCCESS_WEBHOOK":
        return None
    data = event["data"]
    return {"order_id": data["order"]["order_id"], "gateway_payment_id": str(data["payment"]["cf_payment_id"]),
            "amount": Decimal(str(data["payment"]["payment_amount"]))}
