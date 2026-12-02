from django.contrib import admin, messages
from django.db.models import Q
from django.urls import reverse
from django.utils.html import format_html
from django.utils import timezone

from .models import EventPermit, PermitType, VendorCompliance


@admin.register(PermitType)
class PermitTypeAdmin(admin.ModelAdmin):
    """Admins keep LGU rules current here (spec: 'Update LGU Statutes')."""

    list_display = ("name", "code", "scope", "trigger_rule", "issuing_office")
    list_filter = ("scope",)
    search_fields = ("name", "code", "issuing_office")


@admin.register(EventPermit)
class EventPermitAdmin(admin.ModelAdmin):
    list_display = ("event", "permit_type", "status", "reference_no")
    list_filter = ("status", "permit_type")
    exclude = ("document",)  # the raw widget links to the public /media/ path
    readonly_fields = ("file_link",)

    @admin.display(description="File")
    def file_link(self, obj):
        if not obj.pk or not obj.document:
            return "No file"
        url = reverse("permits:event_permit_file", args=[obj.pk])
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Open file</a>', url)


@admin.register(VendorCompliance)
class VendorComplianceAdmin(admin.ModelAdmin):
    """Staff verify the documents vendors upload. Filter by status = Pending,
    open a row to check the file, then use the actions below."""

    list_display = (
        "vendor", "permit_type", "reference_no", "status",
        "expires_on", "expiry_check", "has_file",
    )
    list_filter = ("status", "permit_type")
    search_fields = ("vendor__username", "reference_no", "permit_type__name")
    list_select_related = ("vendor", "permit_type")
    ordering = ("-id",)
    actions = ["verify_documents", "mark_expired"]

    exclude = ("document",)  # the raw widget links to the public /media/ path

    def get_readonly_fields(self, request, obj=None):
        # Whose document it is must not change once it exists.
        return ("vendor", "permit_type", "file_link") if obj else ()

    @admin.display(description="File")
    def file_link(self, obj):
        if not obj.pk or not obj.document:
            return "No file"
        url = reverse("permits:vendor_document_file", args=[obj.pk])
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Open file</a>', url)

    @admin.display(description="File", boolean=True)
    def has_file(self, obj):
        return bool(obj.document)

    @admin.display(description="Expiry check")
    def expiry_check(self, obj):
        if not obj.expires_on:
            return "No expiry date"
        return "Past expiry" if obj.expires_on < timezone.localdate() else "OK"

    @admin.action(description="Verify selected documents", permissions=["change"])
    def verify_documents(self, request, queryset):
        """Only documents with a file that have not already passed their expiry
        date can be verified; the rest are skipped and reported."""
        total = queryset.count()
        eligible = queryset.filter(
            Q(expires_on__isnull=True) | Q(expires_on__gte=timezone.localdate()),
            document__isnull=False,
        ).exclude(document="")
        verified = eligible.update(status=VendorCompliance.Status.VERIFIED)
        self.message_user(request, f"Verified {verified} document(s).", messages.SUCCESS)
        if total - verified:
            self.message_user(
                request,
                f"Skipped {total - verified}: no file attached, or already past the expiry date.",
                messages.WARNING,
            )

    @admin.action(description="Mark selected documents as expired", permissions=["change"])
    def mark_expired(self, request, queryset):
        updated = queryset.update(status=VendorCompliance.Status.EXPIRED)
        self.message_user(request, f"Marked {updated} document(s) as expired.", messages.SUCCESS)