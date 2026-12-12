from django.urls import path

from . import views

app_name = "exports"
urlpatterns = [
    path("paper/<uuid:pk>/", views.paper_exports, name="list"),
    path("paper/<uuid:pk>/generate/", views.generate, name="generate"),
    path("paper/<uuid:pk>/html/<str:kind>/", views.html_preview, name="html"),
    path("download/<uuid:export_id>/", views.download, name="download"),
]
