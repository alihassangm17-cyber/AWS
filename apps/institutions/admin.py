from django.contrib import admin

from .models import Institution, InstitutionMembership, MediaAsset


@admin.register(Institution)
class InstitutionAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active")
    prepopulated_fields = {"slug": ("name",)}


admin.site.register(InstitutionMembership)
admin.site.register(MediaAsset)
