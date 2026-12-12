import uuid

from django.conf import settings
from django.db import models


class ExportKind(models.TextChoices):
    QUESTION_PAPER = "question_paper", "Student question paper"
    ANSWER_KEY = "answer_key", "Answer key"
    MARKING_SCHEME = "marking_scheme", "Detailed marking scheme"
    ASSESSMENT_SHEET = "assessment_sheet", "Teacher assessment sheet"


def export_path(instance, filename):
    return f"exports/{instance.paper.institution_id}/{instance.paper_id}/{instance.id}.pdf"


class PaperExport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    paper = models.ForeignKey("papers.GeneratedPaper", on_delete=models.CASCADE, related_name="exports")
    kind = models.CharField(max_length=20, choices=ExportKind.choices)
    file = models.FileField(upload_to=export_path)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    paper_content_hash = models.CharField(max_length=64)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["paper", "kind"])]
