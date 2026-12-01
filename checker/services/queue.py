"""Starts documents that were waiting for an API key (called when an admin saves a key)."""
import logging
import threading

from django.conf import settings
from django.db import connection
from django.db.models import Q

logger = logging.getLogger(__name__)


def _run_all(ids, full=False):
    from .scan import run_scan
    try:
        for pk in ids:
            try:
                run_scan(pk, full=full)
            except Exception:  # noqa - one bad document must not stop the others
                logger.exception("Waiting scan %s crashed", pk)
    finally:
        connection.close()


def run_in_background(ids, wait=False, full=False):
    t = threading.Thread(target=_run_all, args=(list(ids), full), daemon=True)
    t.start()
    if wait:
        t.join()
    return t


def start_waiting(wait=False):
    """Re-queue every document that was waiting for a key (and old ones that failed only because of the key)
    and start them. Returns how many were started."""
    from checker.models import Submission
    S = Submission.Status
    waiting = Q(scan_unlocked=True) & Q(status=S.QUEUED) | Q(scan_unlocked=True) & (Q(status=S.FAILED) & (
        Q(needs_key=True) | Q(error_message__icontains="API key") | Q(error_message__icontains="credits")))
    ids = list(Submission.objects.filter(waiting).order_by("created_at").values_list("pk", flat=True))
    if not ids:
        return 0
    Submission.objects.filter(pk__in=ids).update(status=S.QUEUED, needs_key=False, error_message="")

    if settings.SCAN_BACKEND == "celery" and not settings.CELERY_TASK_ALWAYS_EAGER:
        from checker.tasks import scan_submission
        for pk in ids:
            scan_submission.delay(pk)
    elif settings.SCAN_BACKEND == "celery":
        # No worker process (local use): scan in a background thread so the admin page doesn't wait.
        run_in_background(ids, wait=wait)
    # SCAN_BACKEND == "cron": the scheduled `process_scan_queue` command picks them up within a minute.
    return len(ids)
