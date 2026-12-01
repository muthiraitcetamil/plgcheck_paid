import hmac
import re


class GatewayError(Exception):
    """A message that is safe to show to the student."""


def safe_equal(a, b):
    return hmac.compare_digest(str(a or ""), str(b or ""))


def digits(phone, length=10):
    d = re.sub(r"\D", "", phone or "")
    return d[-length:] if len(d) >= length else ""
