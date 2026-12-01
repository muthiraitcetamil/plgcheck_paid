from django import forms
from django.contrib.auth.forms import AuthenticationForm

from accounts.models import User
from checker.models import SystemSettings

SECRET_LABELS = {"serper_api_key": "Serper API key", "email_host_password": "Passcode (Gmail App Password)",
                 "razorpay_key_secret": "Razorpay Key Secret", "razorpay_webhook_secret": "Razorpay Webhook Secret",
                 "cashfree_secret": "Cashfree Secret Key (Client Secret)", "payu_salt": "PayU Salt"}


class AdminLoginForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not (user.is_staff or user.is_superuser):
            raise forms.ValidationError("This account does not have admin access.", code="no_admin")


class SecretsForm(forms.ModelForm):
    secret_names = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.secret_names:
            self.fields[name] = forms.CharField(
                required=False, label=SECRET_LABELS[name],
                widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
                help_text=f"Current: {self.instance.masked(name)} \u2014 leave blank to keep it.")
        if self.field_order:
            self.order_fields(self.field_order)

    def save(self, commit=True):
        obj = super().save(commit=False)
        for name in self.secret_names:
            value = (self.cleaned_data.get(name) or "").strip()
            if value:
                setattr(obj, name, value)
        if commit:
            obj.save()
        return obj


def section_form(fields, secrets):
    base = type("SectionBase", (SecretsForm,), {"secret_names": tuple(secrets), "field_order": list(fields)})
    return forms.modelform_factory(SystemSettings, form=base, fields=[f for f in fields if f not in secrets])


class AddUserForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput, required=False,
                               help_text="Leave blank to auto-generate a random password.")

    class Meta:
        model = User
        fields = ["full_name", "email", "username", "phone", "affiliation"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("A user with this email already exists.")
        return email
