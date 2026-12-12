import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class Difficulty(models.TextChoices):
    EASY = "EASY", "Easy"
    MEDIUM = "MEDIUM", "Medium"
    HARD = "HARD", "Hard"


class Cognitive(models.TextChoices):
    REMEMBER = "REMEMBER", "Remember"
    UNDERSTAND = "UNDERSTAND", "Understand"
    APPLY = "APPLY", "Apply"
    ANALYZE = "ANALYZE", "Analyze"
    EVALUATE = "EVALUATE", "Evaluate"
    CREATE = "CREATE", "Create"


class Language(models.TextChoices):
    ENGLISH = "EN", "English"
    URDU = "UR", "Urdu"


class Status(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    IN_REVIEW = "IN_REVIEW", "In review"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    PUBLISHED = "PUBLISHED", "Published"
    ARCHIVED = "ARCHIVED", "Archived"


# (a tuple inside a TextChoices body would be treated as an enum member)
Status.GENERATOR_ELIGIBLE = ("APPROVED", "PUBLISHED")


class Provenance(models.TextChoices):
    ORIGINAL = "ORIGINAL", "Original"
    INSTITUTION_UPLOADED = "INSTITUTION_UPLOADED", "Institution uploaded"
    LICENSED = "LICENSED", "Licensed"
    AI_DRAFT = "AI_DRAFT", "AI-assisted draft"
    EXTRACTED = "EXTRACTED", "Extracted from document"


class RightsStatus(models.TextChoices):
    ORIGINAL = "ORIGINAL", "Original work"
    INSTITUTION_OWNED = "INSTITUTION_OWNED", "Owned by institution"
    LICENSED = "LICENSED", "Licensed for reuse"
    PERMISSION = "PERMISSION", "Permission granted"
    UNKNOWN = "UNKNOWN", "Unknown / unverified"


class MarkingStyle(models.TextChoices):
    KEY = "KEY", "Fixed key (correct option)"
    EXPECTED = "EXPECTED", "Expected answer"
    RUBRIC = "RUBRIC", "Rubric"


class QuestionType(models.Model):
    """Configurable question types (seeded; extendable in admin)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    uses_options = models.BooleanField(default=False)
    allows_parts = models.BooleanField(default=False)
    marking_style = models.CharField(max_length=10, choices=MarkingStyle.choices, default=MarkingStyle.EXPECTED)
    default_marks = models.DecimalField(max_digits=6, decimal_places=2, default=1)
    is_active = models.BooleanField(default=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class QuestionBank(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution = models.ForeignKey("institutions.Institution", null=True, blank=True, on_delete=models.CASCADE, related_name="banks")
    name = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["institution", "name"], name="uniq_bank_name")]

    @property
    def is_shared(self):
        return self.institution_id is None

    @property
    def ownership(self):
        return "PLATFORM_SHARED" if self.is_shared else "INSTITUTION_PRIVATE"

    def __str__(self):
        return self.name


class SourceDocument(models.Model):
    class Kind(models.TextChoices):
        BOOK = "BOOK", "Book / textbook"
        PAST_PAPER = "PAST_PAPER", "Past paper"
        WORKSHEET = "WORKSHEET", "Worksheet"
        UPLOAD = "UPLOAD", "Uploaded file"
        AI = "AI", "AI-assisted"
        OTHER = "OTHER", "Other"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution = models.ForeignKey("institutions.Institution", null=True, blank=True, on_delete=models.CASCADE, related_name="sources")
    title = models.CharField(max_length=250)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.OTHER)
    author_or_publisher = models.CharField(max_length=200, blank=True)
    rights_status = models.CharField(max_length=20, choices=RightsStatus.choices, default=RightsStatus.UNKNOWN)
    notes = models.TextField(blank=True)
    original_filename = models.CharField(max_length=255, blank=True)
    file_sha256 = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class Passage(models.Model):
    """Shared parent content block for comprehension questions (stored once)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bank = models.ForeignKey(QuestionBank, on_delete=models.CASCADE, related_name="passages")
    title = models.CharField(max_length=200)
    content = models.JSONField(default=dict)
    curriculum_subject = models.ForeignKey("academics.CurriculumSubject", on_delete=models.PROTECT, related_name="+")
    chapter = models.ForeignKey("academics.Chapter", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class QuestionQuerySet(models.QuerySet):
    def visible_to(self, institution):
        """Own private questions + shared-bank questions that are generator-eligible."""
        return self.filter(
            Q(bank__institution=institution)
            | Q(bank__institution__isnull=True, status__in=Status.GENERATOR_ELIGIBLE)
        )

    def generator_pool(self, institution):
        return self.visible_to(institution).filter(status__in=Status.GENERATOR_ELIGIBLE)


class Question(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=40)
    bank = models.ForeignKey(QuestionBank, on_delete=models.PROTECT, related_name="questions")
    curriculum_subject = models.ForeignKey("academics.CurriculumSubject", on_delete=models.PROTECT, related_name="questions")
    chapter = models.ForeignKey("academics.Chapter", on_delete=models.PROTECT, related_name="questions")
    topic = models.ForeignKey("academics.Topic", null=True, blank=True, on_delete=models.SET_NULL, related_name="questions")
    outcome = models.ForeignKey("academics.LearningOutcome", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    qtype = models.ForeignKey(QuestionType, on_delete=models.PROTECT, related_name="questions")
    difficulty = models.CharField(max_length=8, choices=Difficulty.choices, default=Difficulty.MEDIUM)
    cognitive_level = models.CharField(max_length=12, choices=Cognitive.choices, default=Cognitive.UNDERSTAND)
    marks = models.DecimalField(max_digits=6, decimal_places=2)
    language = models.CharField(max_length=2, choices=Language.choices, default=Language.ENGLISH)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    provenance = models.CharField(max_length=24, choices=Provenance.choices, default=Provenance.ORIGINAL)
    rights_status = models.CharField(max_length=20, choices=RightsStatus.choices, default=RightsStatus.ORIGINAL)
    source = models.ForeignKey(SourceDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="questions")
    source_note = models.CharField(max_length=250, blank=True, help_text="e.g. page or exercise reference")
    passage = models.ForeignKey(Passage, null=True, blank=True, on_delete=models.SET_NULL, related_name="questions")
    current_version = models.ForeignKey("QuestionVersion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    content_hash = models.CharField(max_length=64, blank=True)
    search_text = models.TextField(blank=True, help_text="Normalised text for search and duplicate detection")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = QuestionQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["bank", "code"], name="uniq_question_code_per_bank"),
            models.CheckConstraint(condition=Q(marks__gt=0), name="question_marks_positive"),
        ]
        indexes = [
            models.Index(fields=["bank", "status"]),
            models.Index(fields=["chapter", "qtype", "difficulty"]),
            models.Index(fields=["content_hash"]),
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return self.code

    @property
    def institution_id(self):
        return self.bank.institution_id

    @property
    def curriculum(self):
        return self.curriculum_subject.grade.curriculum

    @property
    def grade(self):
        return self.curriculum_subject.grade

    @property
    def subject(self):
        return self.curriculum_subject.subject

    @property
    def is_generator_eligible(self):
        return self.status in Status.GENERATOR_ELIGIBLE


class QuestionVersion(models.Model):
    """Immutable content snapshot. Editing creates a new version."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    content = models.JSONField()
    answer = models.JSONField(null=True, blank=True)
    explanation = models.JSONField(null=True, blank=True)
    rubric = models.JSONField(default=list, blank=True)
    marks = models.DecimalField(max_digits=6, decimal_places=2)
    change_note = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["question", "number"], name="uniq_question_version")]
        ordering = ["question", "-number"]

    def __str__(self):
        return f"{self.question.code} v{self.number}"


class QuestionOption(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(QuestionVersion, on_delete=models.CASCADE, related_name="options")
    order = models.PositiveSmallIntegerField()
    content = models.JSONField()
    is_correct = models.BooleanField(default=False)

    class Meta:
        ordering = ["order"]
        constraints = [models.UniqueConstraint(fields=["version", "order"], name="uniq_option_order")]


class QuestionPart(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(QuestionVersion, on_delete=models.CASCADE, related_name="parts")
    order = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=8, blank=True)
    content = models.JSONField()
    marks = models.DecimalField(max_digits=6, decimal_places=2)
    answer = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["order"]
        constraints = [models.UniqueConstraint(fields=["version", "order"], name="uniq_part_order")]


class QuestionReview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="reviews")
    version = models.ForeignKey(QuestionVersion, null=True, on_delete=models.SET_NULL, related_name="+")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    from_status = models.CharField(max_length=10, choices=Status.choices)
    to_status = models.CharField(max_length=10, choices=Status.choices)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
