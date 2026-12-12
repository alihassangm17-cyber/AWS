from django.urls import path

from . import views

app_name = "blueprints"
urlpatterns = [
    path("", views.blueprint_list, name="list"),
    path("<uuid:pk>/delete/", views.blueprint_delete, name="delete"),
]
