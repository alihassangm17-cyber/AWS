import uuid
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class ReusePolicy(models.TextChoices):
    ALLOW = "ALLOW", "Allow reuse"
    PENALIZE = "PENALIZE", "Prefer questions not used recently"
    EXCLUDE = "EXCLUDE", "Exclude questions used recently"


class PaperBlueprint(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution = models.ForeignKey("institutions.Institution", on_delete=models.CASCADE, related_name="blueprints")
    name = models.CharField(max_length=150)
    exam_title = models.CharField(max_length=200, blank=True)
    curriculum_subject = models.ForeignKey("academics.CurriculumSubject", on_delete=models.PROTECT, related_name="+")
    chapters = models.ManyToManyField("academics.Chapter", related_name="+")
    topics = models.ManyToManyField("academics.Topic", blank=True, related_name="+")
    total_marks = models.DecimalField(max_digits=7, decimal_places=2)
    duration_minutes = models.PositiveIntegerField(default=60)
    language = models.CharField(max_length=2, default="EN")
    instructions = models.TextField(blank=True)
    difficulty_distribution = models.JSONField(default=dict, blank=True)  # {"EASY": 30, "MEDIUM": 50, "HARD": 20}
    difficulty_hard = models.BooleanField(default=False)
    difficulty_tolerance = models.PositiveSmallIntegerField(default=15, help_text="percentage points")
    reuse_policy = models.CharField(max_length=10, choices=ReusePolicy.choices, default=ReusePolicy.PENALIZE)
    reuse_window_days = models.PositiveSmallIntegerField(default=90)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["institution", "name"], name="uniq_blueprint_name"),
            models.CheckConstraint(condition=Q(total_marks__gt=0), name="blueprint_total_positive"),
        ]
        ordering = ["-updated_at"]

    def __str__(self):
        return self.name


class BlueprintSection(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    blueprint = models.ForeignKey(PaperBlueprint, on_delete=models.CASCADE, related_name="sections")
    order = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=120)
    instructions = models.CharField(max_length=400, blank=True)
    qtypes = models.ManyToManyField("question_bank.QuestionType", related_name="+")
    marks_per_question = models.DecimalField(max_digits=6, decimal_places=2)
    displayed_count = models.PositiveSmallIntegerField()
    attempt_count = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["order"]
        constraints = [
            models.UniqueConstraint(fields=["blueprint", "order"], name="uniq_blueprint_section_order"),
            models.CheckConstraint(condition=Q(attempt_count__lte=F("displayed_count")), name="attempt_lte_displayed"),
            models.CheckConstraint(condition=Q(marks_per_question__gt=0), name="section_marks_positive"),
        ]

    @property
    def displayed_marks(self):
        return self.marks_per_question * self.displayed_count

    @property
    def attemptable_marks(self):
        return self.marks_per_question * self.attempt_count

    @property
    def is_optional(self):
        return self.attempt_count < self.displayed_count


class BlueprintRule(models.Model):
    class Type(models.TextChoices):
        CHAPTER_WEIGHT = "CHAPTER_WEIGHT", "Chapter weightage (% of displayed marks)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    blueprint = models.ForeignKey(PaperBlueprint, on_delete=models.CASCADE, related_name="rules")
    rule_type = models.CharField(max_length=20, choices=Type.choices, default=Type.CHAPTER_WEIGHT)
    chapter = models.ForeignKey("academics.Chapter", on_delete=models.CASCADE, related_name="+")
    value = models.DecimalField(max_digits=6, decimal_places=2)
    is_hard = models.BooleanField(default=False)
    tolerance = models.PositiveSmallIntegerField(default=10, help_text="percentage points")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["blueprint", "rule_type", "chapter"], name="uniq_blueprint_rule")]
