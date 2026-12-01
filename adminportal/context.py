from django.conf import settings

from checker.models import Payment, Submission


def admin_counts(request):
    if request.path.startswith("/admin-portal/") and request.user.is_authenticated and request.user.is_staff:
        return {"attention_count": Submission.objects.filter(status="failed").count(), "app_build": settings.APP_BUILD,
                "pending_upi": Payment.objects.filter(gateway="upi", status="pending").count()}
    return {}
