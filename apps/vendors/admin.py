from django.contrib import admin

from .models import BoothApplication, BoothTier


@admin.register(BoothTier)
class BoothTierAdmin(admin.ModelAdmin):
    list_display = ("name", "event", "booth_category", "fee", "slots_total")
    list_filter = ("booth_category",)
    search_fields = ("name", "event__title")
    list_select_related = ("event",)


@admin.register(BoothApplication)
class BoothApplicationAdmin(admin.ModelAdmin):
    """Staff override. Unlike the organizer's review page, editing a status here
    does not check tier capacity."""

    list_display = ("vendor", "booth_tier", "status", "applied_at")
    list_filter = ("status",)
    search_fields = ("vendor__username", "booth_tier__name", "booth_tier__event__title")
    list_select_related = ("vendor", "booth_tier__event")