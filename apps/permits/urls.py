from django.urls import path

from . import views

app_name = "permits"

urlpatterns = [
    path("", views.my_documents, name="my_documents"),
    path("<int:permit_pk>/", views.upload_document, name="upload"),
    path("files/vendor/<int:pk>/", views.vendor_document_file, name="vendor_document_file"),
    path("files/event/<int:pk>/", views.event_permit_file, name="event_permit_file"),
    path("events/<slug:slug>/permits/", views.event_permits, name="event_permits"),
    path("events/<slug:slug>/permits/<int:pk>/", views.event_permit_edit, name="event_permit_edit"),
    path("events/<slug:slug>/permits/", views.event_permits, name="event_permits"),
    path("events/<slug:slug>/permits/<int:pk>/", views.event_permit_edit, name="event_permit_edit"),
]