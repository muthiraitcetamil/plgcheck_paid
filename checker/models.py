import uuid
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from .crypto import decrypt, encrypt


def _secret(field):
    return property(lambda self: decrypt(getattr(self, field)),
                    lambda self, value: setattr(self, field, encrypt(value)))


class SystemSettings(models.Model):
    """Singleton (pk=1). Everything here is editable from the custom admin portal at runtime."""

    # ---- Master switch & quotas -------------------------------------------
    system_enabled = models.BooleanField("Scanning enabled system-wide", default=True)
    maintenance_message = models.CharField(max_length=300, blank=True,
                                           default="Scanning is temporarily paused for maintenance. Please try again shortly.")
    daily_quota_per_user = models.PositiveIntegerField("Daily scans per student", default=5)
    max_words_per_scan = models.PositiveIntegerField("Max words per document", default=10000)
    max_pages_per_scan = models.PositiveIntegerField("Max pages per document", default=30)
    max_queries_per_scan = models.PositiveIntegerField(
        "Max web searches per document", default=300,
        help_text="Speed / cost control. Long documents are searched at evenly spread places up to this number. "
                  "Higher finds more copied passages but takes longer and uses more search credits.")

    # ---- Paid mode ---------------------------------------------------------
    payments_enabled = models.BooleanField(
        "Paid mode (charge for scans)", default=False,
        help_text="Off = every scan is free, as before. On = scans above the free limits need payment first.")
    free_max_pages = models.PositiveIntegerField("Free scan: up to this many pages", default=1)
    free_max_words = models.PositiveIntegerField("Free scan: up to this many words", default=300)
    free_scans_per_day = models.PositiveIntegerField("Free scans per student per day", default=2,
                                                     help_text="0 = every scan is paid.")
    base_fee_inr = models.DecimalField("Base fee (\u20b9)", max_digits=8, decimal_places=2, default=Decimal("5"))
    price_per_page_inr = models.DecimalField("Price per page (\u20b9)", max_digits=8, decimal_places=2, default=Decimal("4"))
    min_price_inr = models.DecimalField("Minimum price (\u20b9)", max_digits=8, decimal_places=2, default=Decimal("10"))
    max_price_inr = models.DecimalField("Maximum price (\u20b9)", max_digits=8, decimal_places=2, default=Decimal("1000"))
    revision_discount_percent = models.DecimalField("Revision discount (%)", max_digits=5, decimal_places=2,
                                                    default=Decimal("50"))
    revision_min_overlap_percent = models.DecimalField("Revision discount needs this much unchanged text (%)",
                                                       max_digits=5, decimal_places=2, default=Decimal("50"))
    gateway_order = models.CharField("Gateway order at checkout", max_length=100, default="razorpay,cashfree,payu",
                                     help_text="Comma separated: razorpay, cashfree, payu")
    razorpay_enabled = models.BooleanField("Razorpay on", default=False)
    razorpay_key_id = models.CharField("Razorpay Key ID", max_length=100, blank=True)
    razorpay_secret_enc = models.TextField(blank=True)
    razorpay_webhook_enc = models.TextField(blank=True)
    cashfree_enabled = models.BooleanField("Cashfree on", default=False)
    cashfree_test_mode = models.BooleanField("Cashfree sandbox (test) mode", default=True)
    cashfree_app_id = models.CharField("Cashfree App ID (Client ID)", max_length=100, blank=True)
    cashfree_secret_enc = models.TextField(blank=True)
    payu_enabled = models.BooleanField("PayU on", default=False)
    payu_test_mode = models.BooleanField("PayU test mode", default=True)
    payu_key = models.CharField("PayU Merchant Key", max_length=100, blank=True)
    payu_salt_enc = models.TextField(blank=True)
    upi_enabled = models.BooleanField("Backup UPI on", default=False)
    upi_payee_name = models.CharField("UPI payee name", max_length=100, blank=True)
    upi_id = models.CharField("UPI ID", max_length=100, blank=True, help_text="Example: yourname@okhdfcbank")

    # ---- Serper & finance (admin-only visibility) --------------------------
    serper_key_enc = models.TextField(blank=True)
    usd_rate_auto = models.BooleanField("Detect the USD \u2192 INR rate automatically", default=True)
    usd_to_inr = models.DecimalField("USD \u2192 INR rate", max_digits=8, decimal_places=2, default=Decimal("85.00"),
                                     help_text="Filled in automatically while detection is on.")
    usd_rate_updated = models.DateTimeField(null=True, blank=True)    # last successful automatic lookup
    usd_rate_attempt = models.DateTimeField(null=True, blank=True)    # last try (success or not), to avoid retry storms
    cost_per_query_usd = models.DecimalField("Cost per Serper query (USD)", max_digits=10, decimal_places=5,
                                             default=Decimal("0.001"))

    # ---- Email (signup + password-reset + report-ready mails) --------------
    email_host_user = models.CharField("Your email address", max_length=200, blank=True)
    email_password_enc = models.TextField(blank=True)
    email_host = models.CharField("SMTP server", max_length=200, blank=True, default="smtp.gmail.com",
                                  help_text="Gmail: smtp.gmail.com")
    email_port = models.PositiveIntegerField("SMTP port", default=587,
                                             help_text="587 (STARTTLS) for Gmail. 465 uses SSL.")
    email_last_error = models.CharField(max_length=600, blank=True)   # shown on the admin dashboard

    # ---- Default exclusion rules (students can override per document) -----
    default_include_bibliography = models.BooleanField("Include Bibliography / References by default", default=True)
    default_include_quotes = models.BooleanField('Include direct quotes ("...") by default', default=True)
    default_exclude_short_matches = models.BooleanField("Exclude short matches by default", default=True)
    default_min_match_words = models.PositiveIntegerField("Default minimum match length (words)", default=10)

    class Meta:
        verbose_name_plural = "System settings"

    serper_api_key = _secret("serper_key_enc")
    razorpay_key_secret = _secret("razorpay_secret_enc")
    razorpay_webhook_secret = _secret("razorpay_webhook_enc")
    cashfree_secret = _secret("cashfree_secret_enc")
    payu_salt = _secret("payu_salt_enc")
    email_host_password = _secret("email_password_enc")

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    GATEWAYS = ("razorpay", "cashfree", "payu")

    def gateway_list(self):
        """Gateway names in the admin's preferred order (unknown names ignored, missing ones added at the end)."""
        order = [g.strip().lower() for g in (self.gateway_order or "").split(",")]
        out = [g for g in order if g in self.GATEWAYS]
        return out + [g for g in self.GATEWAYS if g not in out]

    def masked(self, name):
        v = getattr(self, name, "")
        return ("\u2022" * 8 + v[-4:]) if v else "not set"


class Submission(models.Model):
    class Status(models.TextChoices):
        PAYMENT = "payment", "Payment Required"
        VERIFICATION = "verification", "Payment Verification Pending"
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="submissions")
    title = models.CharField(max_length=200)
    file = models.FileField(upload_to="submissions/%Y/%m/", blank=True)
    original_filename = models.CharField(max_length=255, blank=True)
    file_type = models.CharField(max_length=10, default="text")
    file_size = models.PositiveIntegerField(default=0)
    raw_text = models.TextField()
    text = models.TextField()
    text_hash = models.CharField(max_length=64, blank=True)
    language = models.CharField(max_length=30, blank=True)

    word_count = models.PositiveIntegerField(default=0)
    page_count = models.PositiveIntegerField(default=1)
    sentence_count = models.PositiveIntegerField(default=0)
    counted_words = models.PositiveIntegerField(default=0)

    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="revisions")
    overlap_percent = models.FloatField(null=True, blank=True)
    new_sentence_count = models.PositiveIntegerField(default=0)
    est_queries = models.PositiveIntegerField(default=0)

    # Per-submission scan parameters, chosen by the student at upload time
    exclude_bibliography = models.BooleanField(default=True)
    exclude_quotes = models.BooleanField(default=True)
    exclude_short_matches = models.BooleanField(default=True)
    min_match_words = models.PositiveIntegerField(default=10)

    integrity_flags = models.JSONField(default=dict, blank=True)
    similarity_percent = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    error_message = models.TextField(blank=True)
    progress = models.PositiveIntegerField(default=0)   # 0-100, shown to the student while the scan runs
    # Paid mode. The scan engine refuses to run unless scan_unlocked is set by checker.services.gate.unlock_scan().
    fee_inr = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    fee_breakdown = models.JSONField(default=dict, blank=True)
    fee_overridden = models.BooleanField(default=False)
    is_free = models.BooleanField(default=True)
    scan_unlocked = models.BooleanField(default=False)
    unlock_reason = models.CharField(max_length=40, blank=True)
    unlocked_at = models.DateTimeField(null=True, blank=True)
    payment_note = models.CharField(max_length=300, blank=True, help_text="Shown to the student after a UPI rejection.")
    retries = models.PositiveIntegerField(default=0)
    needs_key = models.BooleanField(default=False)   # waiting because no (working) API key was set; starts automatically later
    verify_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"#{self.pk} {self.title}"

    @property
    def is_revision(self):
        return self.parent_id is not None

    def badge(self):
        S = self.Status
        if self.status == S.PAYMENT:
            return f"Payment Required: \u20b9{self.fee_inr:.2f}", "blue"
        if self.status == S.VERIFICATION:
            return "Payment Verification Pending", "orange"
        return {S.QUEUED: ("Queued", "blue"), S.PROCESSING: ("Processing Scan\u2026", "purple"),
               S.COMPLETED: ("Completed", "green"), S.FAILED: ("Scan Failed", "red")}[self.status]

    def chips(self):
        return [("Revision", "purple")] if self.is_revision else []

    def delta_note(self):
        if not self.is_revision or self.overlap_percent is None:
            return ""
        return (f"{self.overlap_percent:g}% match with Submission #{self.parent_id} \u2014 "
                f"{self.new_sentence_count} new sentences need scanning")

    def scan_seconds(self):
        if self.started_at and self.completed_at:
            return (self.completed_at - self.started_at).total_seconds()
        return None

    def exclusion_summary(self):
        parts = []
        parts.append("Bibliography excluded" if self.exclude_bibliography else "Bibliography included")
        parts.append("Quotes excluded" if self.exclude_quotes else "Quotes included")
        if self.exclude_short_matches:
            parts.append(f"Matches under {self.min_match_words} words excluded")
        else:
            parts.append("Short matches included")
        return " \u00b7 ".join(parts)


class Match(models.Model):
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="matches")
    sentence_index = models.PositiveIntegerField()
    start_pos = models.PositiveIntegerField()
    end_pos = models.PositiveIntegerField()
    words = models.PositiveIntegerField(default=0)
    url = models.URLField(max_length=1000)
    domain = models.CharField(max_length=255)
    title = models.CharField(max_length=500, blank=True)
    snippet = models.TextField(blank=True)
    citation_no = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["start_pos"]


class Payment(models.Model):
    class Gateway(models.TextChoices):
        RAZORPAY = "razorpay", "Razorpay"
        CASHFREE = "cashfree", "Cashfree"
        PAYU = "payu", "PayU"
        UPI = "upi", "Backup UPI"

    class Status(models.TextChoices):
        CREATED = "created", "Started"
        PENDING = "pending", "Waiting for admin check"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        REJECTED = "rejected", "Rejected"
        REFUNDED = "refunded", "Refunded"

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="payments")
    gateway = models.CharField(max_length=10, choices=Gateway.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CREATED)
    amount_inr = models.DecimalField(max_digits=10, decimal_places=2)
    order_id = models.CharField(max_length=100, blank=True, db_index=True)      # our / the gateway's order id
    gateway_payment_id = models.CharField(max_length=100, blank=True)
    utr = models.CharField(max_length=12, blank=True, db_index=True)
    proof = models.FileField(upload_to="proofs/%Y/%m/", blank=True)
    note = models.CharField(max_length=300, blank=True)
    test_mode = models.BooleanField(default=False)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def receipt_no(self):
        return f"RCPT-{self.pk:06d}"

    def __str__(self):
        return f"{self.receipt_no} {self.get_gateway_display()} \u20b9{self.amount_inr}"


class ApiUsage(models.Model):
    submission = models.ForeignKey(Submission, null=True, on_delete=models.SET_NULL, related_name="api_usage")
    queries = models.PositiveIntegerField()
    cost_usd = models.DecimalField(max_digits=10, decimal_places=5)
    cost_inr = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)


class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=120)
    detail = models.CharField(max_length=400, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
