"""Database-driven academic hierarchy:
Board -> Curriculum -> Grade -> (Subject offering) -> Chapter -> Topic -> Learning outcome."""
import uuid

from django.db import models


class EducationBoard(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    code = models.SlugField(max_length=40, unique=True)
    country = models.CharField(max_length=60, default="Pakistan")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Curriculum(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    board = models.ForeignKey(EducationBoard, on_delete=models.CASCADE, related_name="curricula")
    name = models.CharField(max_length=150)
    version = models.CharField(max_length=40, blank=True, help_text="e.g. 2024 edition")
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["board", "name", "version"], name="uniq_curriculum")]
        ordering = ["board__name", "name", "version"]
        verbose_name_plural = "curricula"

    def __str__(self):
        return f"{self.board.code} / {self.name} {self.version}".strip()


class GradeLevel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    curriculum = models.ForeignKey(Curriculum, on_delete=models.CASCADE, related_name="grades")
    name = models.CharField(max_length=60)
    level = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["curriculum", "level"], name="uniq_grade_level")]
        ordering = ["curriculum", "level"]

    def __str__(self):
        return f"{self.name}"


class Subject(models.Model):
    """V1 enables English only; others can be added and enabled later with no code change."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.SlugField(max_length=30, unique=True)
    name = models.CharField(max_length=80)
    is_enabled = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class CurriculumSubject(models.Model):
    """A subject offered in a given grade of a curriculum. Chapters hang off this."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    grade = models.ForeignKey(GradeLevel, on_delete=models.CASCADE, related_name="subjects")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="offerings")
    is_enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["grade", "subject"], name="uniq_curriculum_subject")]

    @property
    def curriculum(self):
        return self.grade.curriculum

    def __str__(self):
        return f"{self.grade.curriculum} / {self.grade.name} / {self.subject.name}"


class Chapter(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    curriculum_subject = models.ForeignKey(CurriculumSubject, on_delete=models.CASCADE, related_name="chapters")
    number = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=200)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["curriculum_subject", "number"], name="uniq_chapter_number")]
        ordering = ["curriculum_subject", "number"]

    def __str__(self):
        return f"{self.number}. {self.title}"


class Topic(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    chapter = models.ForeignKey(Chapter, on_delete=models.CASCADE, related_name="topics")
    name = models.CharField(max_length=150)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["chapter", "name"], name="uniq_topic_name")]
        ordering = ["chapter", "order", "name"]

    def __str__(self):
        return self.name


class LearningOutcome(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="outcomes")
    code = models.CharField(max_length=30, blank=True)
    text = models.CharField(max_length=300)

    class Meta:
        ordering = ["topic", "code"]

    def __str__(self):
        return f"{self.code} {self.text}".strip()
