import hashlib
import re
import secrets
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl

from django.conf import settings

from .common import GatewayError, digits, safe_equal

TEST_URL = "https://test.payu.in/_payment"
LIVE_URL = "https://secure.payu.in/_payment"


def configured(cfg):
    return bool(cfg.payu_key and cfg.payu_salt)


def enabled(cfg):
    return cfg.payu_enabled and configured(cfg)


def _sha512(parts):
    return hashlib.sha512("|".join(parts).encode()).hexdigest()


def request_hash(key, txnid, amount, productinfo, firstname, email, udf, salt):
    """key|txnid|amount|productinfo|firstname|email|udf1|udf2|udf3|udf4|udf5||||||salt"""
    return _sha512([key, txnid, amount, productinfo, firstname, email, *udf, "", "", "", "", "", salt])


def response_hash(salt, status, udf, email, firstname, productinfo, amount, txnid, key, additional=""):
    """[additionalCharges|]salt|status||||||udf5|udf4|udf3|udf2|udf1|email|firstname|productinfo|amount|txnid|key"""
    parts = [salt, status, "", "", "", "", "", *reversed(udf), email, firstname, productinfo, amount, txnid, key]
    if additional:
        parts.insert(0, additional)
    return _sha512(parts)


def create_checkout(payment, cfg, user):
    phone = digits(user.phone)
    if not phone:
        raise GatewayError("PayU needs a 10-digit phone number. Please add one under Profile, or choose another way to pay.")
    txnid = f"PC{payment.pk}{secrets.token_hex(4)}"
    amount = f"{payment.amount_inr:.2f}"
    productinfo = f"Plagiarism check {payment.submission_id}"
    firstname = (re.sub(r"[^A-Za-z0-9 ]", "", user.display_name()).split() or ["Student"])[0][:40]
    udf = [str(payment.pk), "", "", "", ""]
    site = settings.SITE_URL.rstrip("/")
    fields = {"key": cfg.payu_key, "txnid": txnid, "amount": amount, "productinfo": productinfo,
              "firstname": firstname, "email": user.email, "phone": phone,
              "surl": f"{site}/pay/payu/return/", "furl": f"{site}/pay/payu/return/",
              "udf1": udf[0], "hash": request_hash(cfg.payu_key, txnid, amount, productinfo, firstname, user.email, udf,
                                                   cfg.payu_salt)}
    payment.order_id = txnid
    payment.save(update_fields=["order_id"])
    return {"type": "payu", "action": TEST_URL if cfg.payu_test_mode else LIVE_URL, "fields": fields}


def _check(data, cfg):
    """Verify the hash PayU puts on every response. Returns (ok, status, amount)."""
    udf = [data.get(f"udf{i}", "") for i in range(1, 6)]
    expected = response_hash(cfg.payu_salt, data.get("status", ""), udf, data.get("email", ""), data.get("firstname", ""),
                             data.get("productinfo", ""), data.get("amount", ""), data.get("txnid", ""),
                             data.get("key", ""), data.get("additionalCharges", ""))
    if not (cfg.payu_salt and safe_equal(data.get("hash", ""), expected) and data.get("key") == cfg.payu_key):
        return False, "", None
    try:
        return True, data.get("status", ""), Decimal(data.get("amount", "0"))
    except InvalidOperation:
        return False, "", None


def verify_return(payment, data, cfg):
    ok, status, amount = _check(data, cfg)
    if not ok or status != "success" or data.get("txnid") != payment.order_id:
        return False, "", None
    return True, data.get("mihpayid", ""), amount


def parse_webhook(body, headers, cfg):
    data = dict(parse_qsl(body.decode(), keep_blank_values=True))
    ok, status, amount = _check(data, cfg)
    if not ok:
        raise GatewayError("bad signature")
    if status != "success":
        return None
    return {"order_id": data.get("txnid", ""), "gateway_payment_id": data.get("mihpayid", ""), "amount": amount}
