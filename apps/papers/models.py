import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class PaperStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    FINAL = "FINAL", "Finalized"


class ValidationState(models.TextChoices):
    VALID = "VALID", "Valid"
    NEEDS_ATTENTION = "NEEDS_ATTENTION", "Needs attention"
    INVALID = "INVALID", "Invalid"


class GeneratedPaper(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution = models.ForeignKey("institutions.Institution", on_delete=models.CASCADE, related_name="papers")
    blueprint = models.ForeignKey("blueprints.PaperBlueprint", null=True, blank=True, on_delete=models.SET_NULL, related_name="papers")
    curriculum_subject = models.ForeignKey("academics.CurriculumSubject", on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=200)
    status = models.CharField(max_length=6, choices=PaperStatus.choices, default=PaperStatus.DRAFT)
    lineage = models.UUIDField(default=uuid.uuid4, db_index=True)
    revision_number = models.PositiveIntegerField(default=1)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children")
    blueprint_snapshot = models.JSONField(default=dict)
    instructions = models.TextField(blank=True)
    duration_minutes = models.PositiveIntegerField(default=60)
    total_marks = models.DecimalField(max_digits=7, decimal_places=2)
    meta = models.JSONField(default=dict, blank=True)         # exam_date, academic_year, exam_code
    design = models.JSONField(default=dict, blank=True)       # normalised design config (see branding.design)
    institution_snapshot = models.JSONField(default=dict, blank=True)   # frozen identity at finalization
    seed = models.BigIntegerField(null=True, blank=True)
    generation_report = models.JSONField(default=dict, blank=True)
    validation_state = models.CharField(max_length=16, choices=ValidationState.choices, default=ValidationState.INVALID)
    validation_report = models.JSONField(default=dict, blank=True)
    history_pointer = models.PositiveIntegerField(default=0)
    content_hash = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    finalized_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    finalized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["lineage", "revision_number"], name="uniq_paper_revision"),
                       models.CheckConstraint(condition=Q(total_marks__gt=0), name="paper_total_positive")]
        indexes = [models.Index(fields=["institution", "-updated_at"])]
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.title} (r{self.revision_number})"

    @property
    def is_final(self):
        return self.status == PaperStatus.FINAL


class GeneratedPaperSection(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    paper = models.ForeignKey(GeneratedPaper, on_delete=models.CASCADE, related_name="sections")
    order = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=120)
    instructions = models.CharField(max_length=400, blank=True)
    display_count = models.PositiveSmallIntegerField()
    attempt_count = models.PositiveSmallIntegerField()
    marks_per_question = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["order"]
        constraints = [models.UniqueConstraint(fields=["paper", "order"], name="uniq_paper_section_order")]


class GeneratedPaperQuestion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    section = models.ForeignKey(GeneratedPaperSection, on_delete=models.CASCADE, related_name="questions")
    order = models.PositiveSmallIntegerField()
    source_question = models.ForeignKey("question_bank.Question", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    source_version = models.ForeignKey("question_bank.QuestionVersion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    marks = models.DecimalField(max_digits=6, decimal_places=2)
    snapshot = models.JSONField()          # independent, editable copy of the question
    is_custom = models.BooleanField(default=False)

    class Meta:
        ordering = ["order"]
        constraints = [models.UniqueConstraint(fields=["section", "order"], name="uniq_paper_question_order")]


class PaperEditEvent(models.Model):
    """Revision history. `state` is the full paper document AFTER the action (seq 0 = initial)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    paper = models.ForeignKey(GeneratedPaper, on_delete=models.CASCADE, related_name="events")
    seq = models.PositiveIntegerField()
    action = models.CharField(max_length=40)
    summary = models.CharField(max_length=300, blank=True)
    state = models.JSONField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["paper", "seq"], name="uniq_paper_event_seq")]
        ordering = ["paper", "seq"]
