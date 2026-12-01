from django.urls import include, path

urlpatterns = [
    path("admin-portal/", include("adminportal.urls")),
    path("", include("accounts.urls")),
    path("", include("checker.urls")),
]
