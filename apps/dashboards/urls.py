from django.urls import path

from . import views

app_name = "dashboards"

urlpatterns = [
    path("", views.dashboard_home, name="home"),
    path("performer/", views.performer_dashboard, name="performer"),
    path("attendee/", views.attendee_dashboard, name="attendee"),
    path("vendor/", views.vendor_dashboard, name="vendor"),
    path("organizer/", views.organizer_dashboard, name="organizer"),
]
