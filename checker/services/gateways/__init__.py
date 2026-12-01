"""Payment gateways. Every module offers the same functions:

    enabled(cfg)                          on in the admin panel AND all keys entered
    create_checkout(payment, cfg, user)   start the payment at the gateway; returns what the browser needs
    verify_return(payment, data, cfg)     the browser came back: confirm it with the gateway's signature or API
    parse_webhook(body, headers, cfg)     the gateway's server called us: check the signature, read the result

Nothing the browser says is trusted; only a signature made with the merchant's secret, or the gateway's own API, counts.
"""
from . import cashfree, payu, razorpay
from .common import GatewayError

MODULES = {"razorpay": razorpay, "cashfree": cashfree, "payu": payu}
LABELS = {"razorpay": "Razorpay", "cashfree": "Cashfree", "payu": "PayU"}


def get(name):
    if name not in MODULES:
        raise GatewayError("Unknown payment gateway.")
    return MODULES[name]


def available(cfg):
    """Gateways that can be offered at checkout, in the admin's preferred order."""
    return [g for g in cfg.gateway_list() if MODULES[g].enabled(cfg)]
