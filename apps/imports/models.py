import uuid

from django.conf import settings
from django.db import models


class BatchStatus(models.TextChoices):
    UPLOADED = "UPLOADED", "Uploaded"
    VALIDATED = "VALIDATED", "Validated"
    IMPORTED = "IMPORTED", "Imported"
    UNSUPPORTED = "UNSUPPORTED", "Unsupported / needs OCR"
    FAILED = "FAILED", "Failed"


class QuestionImportBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution = models.ForeignKey("institutions.Institution", on_delete=models.CASCADE, related_name="import_batches")
    source = models.ForeignKey("question_bank.SourceDocument", null=True, on_delete=models.SET_NULL, related_name="batches")
    filename = models.CharField(max_length=255)
    file_kind = models.CharField(max_length=10)             # csv xlsx docx pdf zip txt
    status = models.CharField(max_length=12, choices=BatchStatus.choices, default=BatchStatus.UPLOADED)
    message = models.TextField(blank=True)
    headers = models.JSONField(default=list)
    mapping = models.JSONField(default=dict)                # canonical field -> source header
    rows = models.JSONField(default=list)                   # staged rows (dicts), never published automatically
    media_map = models.JSONField(default=dict)              # zip member name -> MediaAsset id
    defaults = models.JSONField(default=dict)               # curriculum_subject, rights_status, provenance, ai flag
    imported_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["institution", "-created_at"])]

    def __str__(self):
        return self.filename


class QuestionImportIssue(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(QuestionImportBatch, on_delete=models.CASCADE, related_name="issues")
    row_number = models.PositiveIntegerField()
    level = models.CharField(max_length=7)                  # ERROR | WARNING
    field = models.CharField(max_length=40, blank=True)
    message = models.CharField(max_length=300)

    class Meta:
        ordering = ["row_number", "level"]
        indexes = [models.Index(fields=["batch", "row_number"])]
