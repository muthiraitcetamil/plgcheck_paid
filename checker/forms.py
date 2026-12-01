from django import forms

from accounts.models import User


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["full_name", "phone", "affiliation"]
        labels = {"full_name": "Full name", "phone": "Phone number"}


class UploadForm(forms.Form):
    title = forms.CharField(
        max_length=200, required=True, label="Title",
        error_messages={"required": "Please enter a title for your document."},
        widget=forms.TextInput(attrs={
            "oninvalid": "this.setCustomValidity('Please enter a title for your document.')",
            "oninput": "this.setCustomValidity('')"}))
    file = forms.FileField(required=False, label="Upload file (.pdf, .docx, .txt)")
    text = forms.CharField(required=False, label="\u2026or paste Tamil / English text",
                           widget=forms.Textarea(attrs={"rows": 10}))

    def clean(self):
        data = super().clean()
        has_file, has_text = bool(data.get("file")), bool((data.get("text") or "").strip())
        if not has_file and not has_text:
            raise forms.ValidationError("Upload a file or paste some text.")
        if has_file and has_text:
            raise forms.ValidationError("Use either a file or pasted text, not both.")
        return data


class UpiProofForm(forms.Form):
    utr = forms.CharField(label="12-digit UTR / reference number", min_length=12, max_length=12)
    proof = forms.FileField(label="Payment screenshot or receipt (.jpg, .png, .pdf)")

    def clean_utr(self):
        utr = self.cleaned_data["utr"].strip()
        if not (utr.isdigit() and len(utr) == 12):
            raise forms.ValidationError("The UTR must be exactly 12 digits.")
        return utr

    def clean_proof(self):
        f = self.cleaned_data["proof"]
        ext = f.name.rsplit(".", 1)[-1].lower() if "." in f.name else ""
        if ext not in {"jpg", "jpeg", "png", "pdf"}:
            raise forms.ValidationError("Upload a .jpg, .png or .pdf file.")
        if f.size > 5 * 1024 * 1024:
            raise forms.ValidationError("File is larger than 5 MB.")
        return f
