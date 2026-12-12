
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from .models import MediaAsset

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
    (b"GIF87a", "image/gif", "gif"),
    (b"GIF89a", "image/gif", "gif"),
)

def sniff_image(data: bytes):
    """Return (content_type, ext) by magic bytes. SVG is rejected (script risk)."""
    for sig, ctype, ext in _SIGNATURES:
        if data.startswith(sig):
            return ctype, ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None

def unique_slug(model, base):
    slug, n = base[:100], 1
    while model.objects.filter(slug=slug).exists():
        n += 1
        slug = f"{base[:90]}-{n}"
    return slug

def store_image_asset(*, institution, uploaded_file, kind, user=None) -> MediaAsset:
    """Validate an untrusted upload by content (not filename) and store it privately."""
    if uploaded_file.size > settings.MAX_IMAGE_UPLOAD_BYTES:
        raise ValidationError("Image is too large.")
    data = uploaded_file.read()
    uploaded_file.seek(0)
    sniffed = sniff_image(data)
    if not sniffed:
        raise ValidationError("Unsupported image. Upload a PNG, JPEG, GIF or WebP file.")
    ctype, ext = sniffed
    asset = MediaAsset(
        institution=institution, kind=kind, content_type=ctype, size=len(data),
        sha256=MediaAsset.digest(data), uploaded_by=user,
    )
    asset.file.save(f"upload.{ext}", ContentFile(data), save=False)
    asset.save()
    return asset
