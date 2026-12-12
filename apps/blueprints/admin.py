from django.contrib import admin

from .models import BlueprintRule, BlueprintSection, PaperBlueprint

admin.site.register(PaperBlueprint)
admin.site.register(BlueprintSection)
admin.site.register(BlueprintRule)
