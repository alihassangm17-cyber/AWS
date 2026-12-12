from django.urls import path

from . import views

app_name = "imports"
urlpatterns = [
    path("", views.import_list, name="list"),
    path("template.<str:fmt>", views.import_template, name="template"),
    path("<uuid:pk>/", views.import_detail, name="detail"),
    path("<uuid:pk>/mapping/", views.import_mapping, name="mapping"),
    path("<uuid:pk>/validate/", views.import_validate, name="validate"),
    path("<uuid:pk>/commit/", views.import_commit, name="commit"),
    path("<uuid:pk>/row/<int:row_number>/", views.import_row, name="row"),
]
