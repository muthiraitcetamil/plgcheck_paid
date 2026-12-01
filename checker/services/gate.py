"""THE scan lock. unlock_scan() is the only way a scan can be started, and it only accepts these reasons.
The scan engine itself also refuses to run a document that was never unlocked."""
import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from checker.models import Submission

logger = logging.getLogger(__name__)

ALLOWED_REASONS = {
    "gateway",              # the payment gateway confirmed the payment (webhook / signed return / server check)
    "admin_upi_approval",   # an admin approved the backup-UPI proof
    "free_scan",            # fee is Rs 0: within the free limits
    "free_mode",            # paid mode is off: every scan is free
    "admin_free",           # an admin set the fee to Rs 0
    "admin_rescan",         # admin re-run of a document that was already unlocked
    "retry",                # student retry after a failed scan of an already unlocked document
}
REUSE_REASONS = {"admin_rescan", "retry"}


def unlock_scan(sub, reason, full=False):
    if reason not in ALLOWED_REASONS:
        raise ValueError(f"Unknown unlock reason: {reason}")
    if reason in REUSE_REASONS and not sub.scan_unlocked:
        raise PermissionError("This document has not been paid for or approved, so it cannot be scanned.")
    if reason not in REUSE_REASONS:
        sub.scan_unlocked = True
        sub.unlock_reason = reason
        sub.unlocked_at = timezone.now()
    if not full:
        sub.status = Submission.Status.QUEUED
    sub.error_message = ""
    sub.payment_note = ""
    sub.save()
    dispatch(sub.pk, full)


def dispatch(pk, full=False):
    """Start the scan with whatever runs scans on this installation (thread, Celery worker, or the cron job)."""
    from checker import tasks
    from .queue import run_in_background
    from .scan import run_scan
    if settings.SCAN_BACKEND == "celery":
        if settings.CELERY_TASK_ALWAYS_EAGER and settings.SCAN_THREAD:
            transaction.on_commit(lambda: run_in_background([pk], full=full))
        else:
            transaction.on_commit(lambda: tasks.scan_submission.delay(pk, full))
    elif full:
        transaction.on_commit(lambda: run_scan(pk, full=True))   # cron mode: an admin click runs the re-scan at once
    # cron mode, normal scan: stays QUEUED, `manage.py process_scan_queue` picks it up
