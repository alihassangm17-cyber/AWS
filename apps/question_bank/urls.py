from django.urls import path

from . import views

app_name = "question_bank"
urlpatterns = [
    path("", views.question_list, name="list"),
    path("new/", views.question_create, name="create"),
    path("bulk/", views.bulk_transition, name="bulk"),
    path("upload-image/", views.upload_image, name="upload_image"),
    path("passages/", views.passage_list, name="passages"),
    path("<uuid:pk>/", views.question_detail, name="detail"),
    path("<uuid:pk>/edit/", views.question_edit, name="edit"),
    path("<uuid:pk>/transition/", views.question_transition, name="transition"),
]
