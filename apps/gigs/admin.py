from django.contrib import admin

from .models import GigApplication, GigRole


@admin.register(GigRole)
class GigRoleAdmin(admin.ModelAdmin):
    list_display = ("title", "event", "role_type", "slots_total", "pay_amount", "apply_by", "is_open")
    list_filter = ("role_type", "is_open")
    search_fields = ("title", "event__title")
    list_select_related = ("event",)


@admin.register(GigApplication)
class GigApplicationAdmin(admin.ModelAdmin):
    """Staff override. Unlike the organizer's review page, editing a status here
    does not check role capacity."""

    list_display = ("applicant", "gig_role", "status", "applied_at")
    list_filter = ("status",)
    search_fields = ("applicant__username", "gig_role__title", "gig_role__event__title")
    list_select_related = ("applicant", "gig_role__event")