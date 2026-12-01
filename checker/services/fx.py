"""Automatic USD -> INR exchange rate (admin cost reports only; students never see money values)."""
import logging
from datetime import timedelta
from decimal import Decimal

import requests
from django.utils import timezone

logger = logging.getLogger(__name__)

# Free public sources, no account or key needed. They are tried in order.
SOURCES = [
    ("https://api.frankfurter.app/latest?from=USD&to=INR", lambda j: j["rates"]["INR"]),
    ("https://open.er-api.com/v6/latest/USD", lambda j: j["rates"]["INR"]),
]
MAX_AGE = timedelta(hours=12)       # how old the rate may get before it is refreshed
RETRY_AFTER = timedelta(minutes=30)  # when offline, don't retry on every page load


def fetch_rate(timeout=4):
    for url, pick in SOURCES:
        try:
            r = requests.get(url, timeout=timeout)
            r.raise_for_status()
            value = float(pick(r.json()))
            if 20 < value < 500:     # sanity check
                return Decimal(str(round(value, 2))).quantize(Decimal("0.01"))
        except Exception as exc:  # noqa
            logger.warning("USD rate lookup failed (%s): %s", url, exc)
    return None


def refresh_now():
    """Look the rate up right now and save it. Returns {"ok": bool, "rate": str, "message": str}."""
    from checker.models import SystemSettings
    cfg = SystemSettings.load()
    now = timezone.now()
    rate = fetch_rate()
    cfg.usd_rate_attempt = now
    if rate is None:
        cfg.save(update_fields=["usd_rate_attempt"])
        return {"ok": False, "rate": str(cfg.usd_to_inr),
                "message": "Could not look up the rate (no internet?). The saved rate is still used."}
    cfg.usd_to_inr, cfg.usd_rate_updated = rate, now
    cfg.save(update_fields=["usd_to_inr", "usd_rate_updated", "usd_rate_attempt"])
    return {"ok": True, "rate": str(rate), "message": f"1 USD = \u20b9{rate}"}


def ensure_fresh():
    """Keep the saved rate current. Cheap: does nothing unless detection is on and the rate is old."""
    from checker.models import SystemSettings
    cfg = SystemSettings.load()
    if not cfg.usd_rate_auto:
        return cfg
    now = timezone.now()
    if cfg.usd_rate_updated and now - cfg.usd_rate_updated < MAX_AGE:
        return cfg
    if cfg.usd_rate_attempt and now - cfg.usd_rate_attempt < RETRY_AFTER:
        return cfg
    refresh_now()
    return SystemSettings.load()


def ensure_fresh_async():
    """Same as ensure_fresh() but in a background thread, so a slow lookup never delays a scan."""
    import threading

    def work():
        from django.db import connection
        try:
            ensure_fresh()
        except Exception:  # noqa
            logger.exception("Background USD rate lookup failed")
        finally:
            connection.close()
    threading.Thread(target=work, daemon=True).start()
