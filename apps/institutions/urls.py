from django.urls import path

from . import views

app_name = "institutions"
urlpatterns = [
    path("settings/", views.settings_view, name="settings"),
    path("users/", views.users, name="users"),
    path("users/<uuid:membership_id>/", views.member_update, name="member_update"),
    path("switch/<uuid:institution_id>/", views.switch, name="switch"),
    path("no-workspace/", views.no_workspace, name="no_workspace"),
    path("assets/<uuid:asset_id>/", views.asset, name="asset"),
]
