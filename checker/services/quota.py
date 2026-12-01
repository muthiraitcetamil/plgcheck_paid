"""The daily-quota gate. This is the free version's only usage control (no payments)."""
from datetime import timedelta

from django.utils import timezone

from checker.models import Submission


class QuotaExceeded(Exception):
    def __init__(self, limit, next_reset):
        self.limit = limit
        self.next_reset = next_reset
        super().__init__(f"Daily limit of {limit} scans reached.")


def today_count(user):
    return Submission.objects.filter(user=user, created_at__date=timezone.localdate()).count()


def free_today_count(user):
    """Free scans this student already used today (paid mode)."""
    return Submission.objects.filter(user=user, is_free=True, created_at__date=timezone.localdate()).count()


def next_reset():
    tomorrow = timezone.localdate() + timedelta(days=1)
    naive_midnight = timezone.datetime.combine(tomorrow, timezone.datetime.min.time())
    return timezone.make_aware(naive_midnight) if timezone.is_naive(naive_midnight) else naive_midnight


def check(user, cfg):
    used = today_count(user)
    if used >= cfg.daily_quota_per_user:
        raise QuotaExceeded(cfg.daily_quota_per_user, next_reset())
    return used
