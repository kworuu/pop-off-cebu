from django.urls import path

from . import views

app_name = "gigs"

urlpatterns = [
    path("", views.role_directory, name="role_directory"),
    path("events/<slug:slug>/roles/new/", views.role_create, name="role_create"),
    path("roles/<int:pk>/edit/", views.role_edit, name="role_edit"),
    path("roles/<int:pk>/delete/", views.role_delete, name="role_delete"),
    path("roles/<int:pk>/apply/", views.apply_to_role, name="apply"),
    path("applications/", views.my_applications, name="my_applications"),
    path("applications/<int:pk>/withdraw/", views.withdraw_application, name="withdraw"),
    path("events/<slug:slug>/applications/", views.event_applications, name="event_applications"),
    path("applications/<int:pk>/review/", views.review_application, name="review"),
]