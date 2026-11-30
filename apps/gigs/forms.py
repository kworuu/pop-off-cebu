from django import forms
from django.utils import timezone

from apps.core.capacity import APPROVED
from apps.events.forms import DT_FORMAT

from .models import GigApplication, GigRole


class GigRoleForm(forms.ModelForm):
    """Organizer create/edit form for one gig role of one event.

    The event is passed in so dates can be checked against it. Editing may not
    drop the slots below the number of performers already approved.
    """

    class Meta:
        model = GigRole
        fields = (
            "title", "role_type", "description", "slots_total",
            "pay_amount", "call_time", "apply_by", "is_open",
        )
        labels = {
            "title": "Role title",
            "role_type": "Type of gig",
            "slots_total": "Number of slots",
            "pay_amount": "Pay per performer (PHP)",
            "call_time": "Call time",
            "apply_by": "Apply by",
            "is_open": "Open for applications",
        }
        help_texts = {
            "pay_amount": "Leave blank if the fee will be agreed with each performer.",
            "call_time": "When performers should arrive. Setup crews often arrive before the event starts.",
            "apply_by": "Last day performers can apply. Must be on or before the first day of the event.",
            "is_open": "Untick to stop taking applications without deleting the role.",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "call_time": forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DT_FORMAT),
            "apply_by": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.event = event
        self.fields["call_time"].input_formats = [DT_FORMAT, "%Y-%m-%dT%H:%M:%S"]

    def clean(self):
        cleaned = super().clean()

        slots = cleaned.get("slots_total")
        if slots is not None and slots < 1:
            self.add_error("slots_total", "Offer at least one slot.")
        elif slots is not None and self.instance.pk:
            approved = self.instance.applications.filter(status=APPROVED).count()
            if slots < approved:
                self.add_error(
                    "slots_total",
                    f"{approved} performer(s) are already approved, so you can't offer fewer than {approved} slots.",
                )

        pay = cleaned.get("pay_amount")
        if pay is not None and pay < 0:
            self.add_error("pay_amount", "Pay can't be negative.")

        call_time = cleaned.get("call_time")
        if call_time and call_time > self.event.end_at:
            self.add_error("call_time", "The call time must be before the event ends.")

        apply_by = cleaned.get("apply_by")
        if apply_by:
            first_day = timezone.localtime(self.event.start_at).date()
            if apply_by > first_day:
                self.add_error("apply_by", "Applications must close on or before the first day of the event.")
            elif "apply_by" in self.changed_data and apply_by < timezone.localdate():
                # Only checked when the date was just changed, so an organizer can
                # still edit a role whose old deadline has already passed.
                self.add_error("apply_by", "The application deadline can't be in the past.")
        return cleaned


class GigApplicationForm(forms.ModelForm):
    """A performer's application. Stage name and portfolio link are read from
    the performer's profile, never retyped per application."""

    class Meta:
        model = GigApplication
        fields = ("rate_amount", "cover_note")
        labels = {"rate_amount": "Your rate (PHP)", "cover_note": "Cover note"}
        help_texts = {
            "rate_amount": "Leave blank to accept the pay listed for this role.",
            "cover_note": "Tell the organizer why you are a good fit.",
        }
        widgets = {"cover_note": forms.Textarea(attrs={"rows": 5})}

    def clean_rate_amount(self):
        rate = self.cleaned_data.get("rate_amount")
        if rate is not None and rate < 0:
            raise forms.ValidationError("Your rate can't be negative.")
        return rate