import uuid

from django.db import models


class PaperTemplate(models.TextChoices):
    CLASSIC = "CLASSIC", "Classic examination layout"
    MODERN = "MODERN", "Modern institutional layout"
    BOARD = "BOARD", "Traditional board-style layout"


class PaperDesignProfile(models.Model):
    """A named, reusable paper design. Papers copy the config (snapshot) when created."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution = models.ForeignKey("institutions.Institution", on_delete=models.CASCADE, related_name="design_profiles")
    name = models.CharField(max_length=120)
    template = models.CharField(max_length=10, choices=PaperTemplate.choices, default=PaperTemplate.CLASSIC)
    config = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["institution", "name"], name="uniq_design_name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class InstitutionBranding(models.Model):
    institution = models.OneToOneField("institutions.Institution", on_delete=models.CASCADE, related_name="branding")
    logo = models.ForeignKey("institutions.MediaAsset", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    header_text = models.CharField(max_length=250, blank=True)
    footer_text = models.CharField(max_length=250, blank=True)
    default_design = models.ForeignKey(PaperDesignProfile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Branding of {self.institution}"
