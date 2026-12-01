from django.urls import path
from django.views.generic import RedirectView

from . import views

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="ap_dashboard", permanent=False)),
    path("login/", views.admin_login, name="ap_login"),
    path("logout/", views.admin_logout, name="ap_logout"),
    path("dashboard/", views.dashboard, name="ap_dashboard"),

    path("documents/", views.documents, name="ap_documents"),
    path("documents/<int:pk>/", views.document, name="ap_document"),
    path("documents/<int:pk>/download/", views.document_download, name="ap_document_download"),

    path("students/", views.students, name="ap_students"),
    path("students/add/", views.student_add, name="ap_student_add"),
    path("students/<int:pk>/", views.student, name="ap_student"),

    path("settings/<slug:section>/", views.settings_page, name="ap_settings"),
    path("settings/serper/test/", views.serper_test, name="ap_serper_test"),
    path("settings/remove/<slug:name>/", views.secret_remove, name="ap_secret_remove"),
    path("settings/fx/refresh/", views.fx_refresh, name="ap_fx_refresh"),
    path("settings/email/test/", views.email_test, name="ap_email_test"),

    path("payments/", views.payments_list, name="ap_payments"),
    path("payments/<int:pk>/approve/", views.payment_approve, name="ap_payment_approve"),
    path("payments/<int:pk>/reject/", views.payment_reject, name="ap_payment_reject"),
    path("payments/<int:pk>/refund/", views.payment_refund, name="ap_payment_refund"),
    path("payments/<int:pk>/proof/", views.payment_proof, name="ap_payment_proof"),
    path("revenue/", views.revenue, name="ap_revenue"),
    path("analytics/", views.analytics, name="ap_analytics"),
    path("reports/", views.reports_page, name="ap_reports"),
    path("logs/", views.logs, name="ap_logs"),
    path("reports/<slug:kind>.csv", views.report_download, name="ap_report"),
    path("password/", views.change_password, name="ap_password"),
]
