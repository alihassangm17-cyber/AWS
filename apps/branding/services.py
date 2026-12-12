import uuid

from django.core.exceptions import ValidationError

from apps.institutions.models import MediaAsset

from .design import asset_ids, normalize_design
from .models import InstitutionBranding, PaperDesignProfile


def get_branding(institution) -> InstitutionBranding:
    obj, _ = InstitutionBranding.objects.get_or_create(institution=institution)
    return obj


def validated_design(institution, raw) -> dict:
    """Normalise and verify every referenced asset belongs to this institution."""
    cfg = normalize_design(raw)
    ids = asset_ids(cfg)
    for i in ids:
        try:
            uuid.UUID(i)
        except ValueError:
            raise ValidationError("Invalid asset reference.")
    found = set(str(x) for x in MediaAsset.objects.filter(institution=institution, id__in=ids).values_list("id", flat=True))
    if found != ids:
        raise ValidationError("A referenced image does not belong to this institution.")
    return cfg


def default_design_config(institution) -> dict:
    branding = get_branding(institution)
    if branding.default_design_id:
        return normalize_design(branding.default_design.config | {"template": branding.default_design.template})
    return normalize_design({"template": "CLASSIC"})


def ensure_default_profiles(institution):
    """Create the three built-in templates for an institution (idempotent)."""
    from .design import preset_for

    names = {"CLASSIC": "Classic", "MODERN": "Modern", "BOARD": "Board style"}
    created = []
    for key, name in names.items():
        obj, was = PaperDesignProfile.objects.get_or_create(
            institution=institution, name=name, defaults={"template": key, "config": preset_for(key)}
        )
        created.append(obj)
    branding = get_branding(institution)
    if not branding.default_design_id:
        branding.default_design = created[0]
        branding.save(update_fields=["default_design"])
    return created


def build_identity(institution, design):
    """Effective institution identity for a paper: per-paper overrides win over the permanent profile."""
    branding = get_branding(institution)
    logo = None if design.get("hide_logo") else (design.get("logo_asset_id") or (str(branding.logo_id) if branding.logo_id else None))
    return {
        "name": design.get("institution_name_override") or institution.name,
        "tagline": design.get("tagline_override") or institution.tagline,
        "address": institution.address, "phone": institution.phone, "email": institution.email, "website": institution.website,
        "logo_asset_id": logo, "header_text": design.get("header_text") or branding.header_text,
        "footer_text": branding.footer_text,
    }
