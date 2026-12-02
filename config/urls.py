from django.contrib import admin
from django.urls import include, path, re_path
from django.conf import settings
from django.views.static import serve
from config import settings

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", include("apps.login.urls")),
    path("register/", include("apps.register.urls")),
    path("profiles/", include("apps.profiles.urls")),
    path("settings/", include("apps.user_settings.urls")),
    path("events/", include("apps.events.urls")),
    path("vendors/", include("apps.vendors.urls")),
    path("documents/", include("apps.permits.urls")),
    path("gigs/", include("apps.gigs.urls")),
    path("dashboard/", include("apps.dashboards.urls")),
    path("", include("apps.home.urls")),
]

if settings.DEBUG:
    # Public uploads only (profile photos, event covers). Everything under
    # media/permits/ is private and is served by the permits download views.
    urlpatterns += [
        re_path(r"^media/(?P<path>(?!permits/).*)$", serve, {"document_root": settings.MEDIA_ROOT}),
    ]