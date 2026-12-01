import hashlib
import hmac
import json
from decimal import Decimal

import requests
from django.conf import settings

from .common import GatewayError, safe_equal

API = "https://api.razorpay.com/v1"


def configured(cfg):
    return bool(cfg.razorpay_key_id and cfg.razorpay_key_secret)


def enabled(cfg):
    return cfg.razorpay_enabled and configured(cfg)


def create_checkout(payment, cfg, user):
    paise = int(payment.amount_inr * 100)
    try:
        r = requests.post(f"{API}/orders", auth=(cfg.razorpay_key_id, cfg.razorpay_key_secret), timeout=15,
                          json={"amount": paise, "currency": "INR", "receipt": f"pay{payment.pk}",
                                "notes": {"payment_id": str(payment.pk), "submission_id": str(payment.submission_id)}})
    except requests.RequestException:
        raise GatewayError("Razorpay could not be reached. Please choose another way to pay.")
    if r.status_code != 200:
        raise GatewayError("Razorpay could not start the payment. Please choose another way to pay.")
    order = r.json()
    payment.order_id = order["id"]
    payment.save(update_fields=["order_id"])
    return {"type": "razorpay", "key": cfg.razorpay_key_id, "order_id": order["id"], "amount": paise,
            "currency": "INR", "name": settings.EMAIL_FROM_NAME, "description": f"Plagiarism check #{payment.submission_id}",
            "email": user.email, "contact": user.phone}


def verify_return(payment, data, cfg):
    """The browser returns order id, payment id and a signature made with our secret."""
    order_id, pid, sig = data.get("razorpay_order_id", ""), data.get("razorpay_payment_id", ""), data.get("razorpay_signature", "")
    expected = hmac.new(cfg.razorpay_key_secret.encode(), f"{order_id}|{pid}".encode(), hashlib.sha256).hexdigest()
    if not (order_id and pid and order_id == payment.order_id and safe_equal(sig, expected)):
        return False, "", None
    return True, pid, None          # the order amount was fixed by us when the order was created


def parse_webhook(body, headers, cfg):
    expected = hmac.new((cfg.razorpay_webhook_secret or "").encode(), body, hashlib.sha256).hexdigest()
    if not cfg.razorpay_webhook_secret or not safe_equal(headers.get("X-Razorpay-Signature", ""), expected):
        raise GatewayError("bad signature")
    event = json.loads(body)
    if event.get("event") not in ("payment.captured", "order.paid"):
        return None
    ent = event["payload"]["payment"]["entity"]
    return {"order_id": ent["order_id"], "gateway_payment_id": ent["id"], "amount": Decimal(ent["amount"]) / 100}
