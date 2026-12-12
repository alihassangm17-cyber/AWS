from django.contrib import admin

from .models import QuestionImportBatch, QuestionImportIssue

admin.site.register(QuestionImportBatch)
admin.site.register(QuestionImportIssue)
