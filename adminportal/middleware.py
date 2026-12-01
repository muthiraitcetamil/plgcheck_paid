from urllib.parse import quote

from django.conf import settings
from django.shortcuts import redirect, render


class AdminPortalGuardMiddleware:
    """RBAC for every /admin-portal/* route except the admin login page itself."""
    PREFIX = "/admin-portal/"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith(self.PREFIX) and path != settings.ADMIN_PORTAL_LOGIN_URL:
            user = request.user
            if not user.is_authenticated:
                return redirect(f"{settings.ADMIN_PORTAL_LOGIN_URL}?next={quote(request.get_full_path())}")
            if not (user.is_active and (user.is_staff or user.is_superuser)):
                return render(request, "adminportal/denied.html", status=403)
        return self.get_response(request)
