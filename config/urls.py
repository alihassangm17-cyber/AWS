from django.contrib import admin
from django.urls import include, path

from apps.institutions.views import dashboard

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("", dashboard, name="dashboard"),
    path("institution/", include("apps.institutions.urls")),
    path("questions/", include("apps.question_bank.urls")),
    path("academics/", include("apps.academics.urls")),
    path("imports/", include("apps.imports.urls")),
    path("blueprints/", include("apps.blueprints.urls")),
    path("generator/", include("apps.generator.urls")),
    path("papers/", include("apps.papers.urls")),
    path("design/", include("apps.branding.urls")),
    path("exports/", include("apps.exports.urls")),
]
