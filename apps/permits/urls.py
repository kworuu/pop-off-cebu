from django.urls import path

from . import views

app_name = "permits"

urlpatterns = [
    path("", views.my_documents, name="my_documents"),
    path("<int:permit_pk>/", views.upload_document, name="upload"),
]