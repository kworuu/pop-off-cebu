from django.urls import path

from . import views

app_name = "dashboards"

urlpatterns = [
    path("", views.dashboard_home, name="home"),
    path("performer/", views.performer_dashboard, name="performer"),
    path("attendee/", views.attendee_dashboard, name="attendee"),
]
