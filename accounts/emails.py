import logging

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


def _send(subject, body, to):
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [to], fail_silently=False)
    except Exception:  # noqa - email problems must never break signup / scan flows
        logger.exception("Email to %s failed", to)


def send_welcome(user, raw_password, created_by_admin=False):
    lines = [f"Hello {user.display_name()},", ""]
    lines.append("An administrator created your PlagCheck Pro account." if created_by_admin
                 else "Your PlagCheck Pro account has been created.")
    lines += ["", f"Username: {user.username}"]
    if settings.SEND_PASSWORD_IN_WELCOME_EMAIL:
        lines.append(f"Password: {raw_password}")
        lines += ["", "Please change this password after you sign in, and delete this email."]
    lines += ["", f"Log in: {settings.SITE_URL.rstrip('/')}/login/"]
    _send("Your PlagCheck Pro account", "\n".join(lines), user.email)


def send_scan_complete(sub):
    _send(f"Your similarity report is ready \u2013 \u201c{sub.title}\u201d",
          f"Hello {sub.user.display_name()},\n\nThe similarity scan for \u201c{sub.title}\u201d has finished "
          f"({sub.similarity_percent}% similarity). View the full report here:\n\n"
          f"{settings.SITE_URL.rstrip('/')}/submission/{sub.pk}/", sub.user.email)


def send_payment_confirmed(pay):
    sub = pay.submission
    _send(f"Payment received \u2013 receipt {pay.receipt_no}",
          f"Hello {sub.user.display_name()},\n\nWe received your payment of \u20b9{pay.amount_inr:.2f} for "
          f"\u201c{sub.title}\u201d (receipt {pay.receipt_no}). Your check has started; the report will appear on your "
          f"dashboard when it finishes.\n\n{settings.SITE_URL.rstrip('/')}/submission/{sub.pk}/", sub.user.email)


def send_payment_rejected(sub, reason):
    _send(f"Payment could not be verified for \u201c{sub.title}\u201d",
          f"Hello {sub.user.display_name()},\n\nWe could not verify your UPI payment proof for \u201c{sub.title}\u201d.\n"
          f"Reason: {reason}\n\nPlease open the document and pay again:\n"
          f"{settings.SITE_URL.rstrip('/')}/submission/{sub.pk}/", sub.user.email)
