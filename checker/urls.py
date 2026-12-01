from django.urls import path
from django.views.generic import RedirectView

from . import views

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="dashboard", permanent=False)),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("history/", views.history, name="history"),
    path("profile/", views.profile, name="profile"),
    path("account/password/", views.account_password, name="account_password"),
    path("upload/", views.upload, name="upload"),
    path("upload/<int:parent_id>/revise/", views.upload, name="revise"),
    path("submission/<int:pk>/", views.detail, name="detail"),
    path("submission/<int:pk>/status/", views.status_json, name="status_json"),
    path("submission/<int:pk>/download/", views.download_original, name="download_original"),
    path("submission/<int:pk>/report.pdf", views.report_pdf, name="report_pdf"),
    path("verify/<uuid:token>/", views.verify_public, name="verify"),

    # payments
    path("submission/<int:pk>/pay/", views.checkout, name="checkout"),
    path("submission/<int:pk>/pay/<slug:gateway>/", views.pay_start, name="pay_start"),
    path("submission/<int:pk>/upi-proof/", views.upi_proof, name="upi_proof"),
    path("submission/<int:pk>/upi-qr.png", views.upi_qr, name="upi_qr"),
    path("submission/<int:pk>/retry/", views.retry, name="retry"),
    path("pay/razorpay/verify/", views.razorpay_verify, name="razorpay_verify"),
    path("pay/cashfree/return/", views.cashfree_return, name="cashfree_return"),
    path("pay/payu/return/", views.payu_return, name="payu_return"),
    path("webhooks/<slug:gateway>/", views.gateway_webhook, name="gateway_webhook"),
    path("payments/", views.payments_history, name="payments"),
    path("payments/<int:pk>/receipt/", views.receipt, name="receipt"),
]
