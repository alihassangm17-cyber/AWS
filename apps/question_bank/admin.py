from django.contrib import admin

from .models import Passage, Question, QuestionBank, QuestionType, SourceDocument


@admin.register(QuestionType)
class QuestionTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "marking_style", "uses_options", "allows_parts", "is_active", "order")


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("code", "bank", "qtype", "chapter", "status", "marks")
    list_filter = ("status", "qtype", "provenance")
    search_fields = ("code",)


admin.site.register(QuestionBank)
admin.site.register(SourceDocument)
admin.site.register(Passage)
