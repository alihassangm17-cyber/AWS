from django.urls import path

from . import views

app_name = "branding"
urlpatterns = [
    path("", views.studio_index, name="studio"),
    path("upload/", views.upload, name="upload"),
    path("paper/<uuid:paper_id>/", views.studio, name="paper"),
    path("profile/<uuid:profile_id>/", views.studio, name="profile"),
    path("profile/<uuid:profile_id>/default/", views.set_default, name="default"),
]
