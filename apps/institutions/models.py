import hashlib
import uuid

from django.conf import settings
from django.db import models


class Role(models.TextChoices):
    OWNER = "OWNER", "Institution Owner"
    ADMIN = "ADMIN", "Institution Administrator"
    TEACHER = "TEACHER", "Teacher"
    REVIEWER = "REVIEWER", "Question Reviewer"


class Institution(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=120, unique=True)
    tagline = models.CharField(max_length=200, blank=True)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=60, blank=True)
    email = models.EmailField(blank=True)
    website = models.URLField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class InstitutionMembership(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    institution = models.ForeignKey(Institution, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=12, choices=Role.choices)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "institution"], name="uniq_membership")]
        indexes = [models.Index(fields=["institution", "role"])]

    def __str__(self):
        return f"{self.user} @ {self.institution} ({self.role})"


class AssetKind(models.TextChoices):
    LOGO = "LOGO", "Logo"
    WATERMARK = "WATERMARK", "Watermark image"
    BANNER = "BANNER", "Banner"
    QUESTION_IMAGE = "QUESTION_IMAGE", "Question image"


def asset_upload_path(instance, filename):
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    return f"institutions/{instance.institution_id}/{instance.id}.{ext}"


class MediaAsset(models.Model):
    """Binary media stored on private storage; JSON/DB rows only reference it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution = models.ForeignKey(Institution, on_delete=models.CASCADE, related_name="assets")
    kind = models.CharField(max_length=20, choices=AssetKind.choices)
    file = models.FileField(upload_to=asset_upload_path)
    content_type = models.CharField(max_length=40)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["institution", "kind"])]

    def __str__(self):
        return f"{self.kind} {self.id}"

    @staticmethod
    def digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()
