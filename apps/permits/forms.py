import os
import uuid

from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.utils import timezone

from .constants import ALLOWED_DOCUMENT_EXTENSIONS, MAX_DOCUMENT_BYTES
from .models import EventPermit, VendorCompliance

# First bytes of each allowed type. The extension alone is easy to fake.
_SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
}


def validate_document_file(uploaded):
    """Reject files that are not a real PDF, JPG or PNG, or are over the size limit."""
    ext = os.path.splitext(uploaded.name)[1].lower()
    if ext not in ALLOWED_DOCUMENT_EXTENSIONS:
        raise forms.ValidationError("Upload a PDF, JPG or PNG file.")
    if uploaded.size > MAX_DOCUMENT_BYTES:
        raise forms.ValidationError("The file is larger than 5 MB.")
    uploaded.seek(0)
    head = uploaded.read(8)
    uploaded.seek(0)
    if not any(head.startswith(sig) for sig in _SIGNATURES[ext]):
        raise forms.ValidationError("This file does not look like a real %s." % ext.lstrip(".").upper())
    return ext


class VendorDocumentForm(forms.ModelForm):
    """A vendor's own upload. Status is never a field: every save by the vendor
    puts the record back to PENDING (see the view), so staff must re-verify."""

    class Meta:
        model = VendorCompliance
        fields = ("document", "reference_no", "issued_on", "expires_on")
        labels = {
            "document": "Document file (PDF, JPG or PNG, max 5 MB)",
            "reference_no": "Reference or permit number",
            "issued_on": "Date issued (optional)",
            "expires_on": "Expiry date",
        }
        widgets = {
            "document": forms.FileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
            "issued_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "expires_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reference_no"].required = True
        self.fields["expires_on"].required = True
        has_file = bool(self.instance.pk and self.instance.document)
        self.fields["document"].required = not has_file

    def clean_document(self):
        document = self.cleaned_data.get("document")
        if isinstance(document, UploadedFile):  # a new upload, not the file on record
            ext = validate_document_file(document)
            document.name = uuid.uuid4().hex + ext  # no original filename on disk
        return document

    def clean(self):
        cleaned = super().clean()
        issued, expires = cleaned.get("issued_on"), cleaned.get("expires_on")
        if expires and expires < timezone.localdate():
            self.add_error("expires_on", "This document has already expired.")
        if issued and expires and expires < issued:
            self.add_error("expires_on", "The expiry date must be after the issue date.")
        return cleaned




class EventPermitForm(forms.ModelForm):
    """An organizer recording progress on one permit of their event."""

    class Meta:
        model = EventPermit
        fields = ("status", "reference_no", "notes", "document")
        labels = {
            "status": "Where is this permit?",
            "reference_no": "Reference or receipt number",
            "notes": "Notes (optional)",
            "document": "Scan or photo (PDF, JPG or PNG, max 5 MB, optional)",
        }
        help_texts = {"reference_no": "Required once the permit is approved."}
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 3}),
            "document": forms.FileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
        }

    def clean_document(self):
        document = self.cleaned_data.get("document")
        if isinstance(document, UploadedFile):  # a new upload, not the file on record
            ext = validate_document_file(document)
            document.name = uuid.uuid4().hex + ext  # no original filename on disk
        return document

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("status") == EventPermit.Status.APPROVED and not (cleaned.get("reference_no") or "").strip():
            self.add_error("reference_no", "Enter the reference number the office gave you.")
        return cleaned