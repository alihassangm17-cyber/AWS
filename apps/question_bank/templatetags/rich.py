from django import template
from django.urls import reverse
from django.utils.safestring import mark_safe

from apps.question_bank import richtext

register = template.Library()


def default_resolver(asset_id):
    try:
        return reverse("institutions:asset", args=[asset_id])
    except Exception:
        return None


@register.simple_tag(takes_context=True)
def rich(context, doc):
    """Render a structured document. A pdf/preview renderer supplies `asset_resolver`."""
    if not doc:
        return ""
    resolver = context.get("asset_resolver") or default_resolver
    return mark_safe(richtext.to_html(doc, resolver))


@register.filter
def plain(doc):
    return richtext.plain_text(doc) if doc else ""


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def money(value):
    """Render marks without trailing zeros: 5.00 -> 5, 2.50 -> 2.5"""
    from decimal import Decimal
    try:
        d = Decimal(str(value))
    except Exception:
        return value
    s = format(d.normalize(), "f")
    return s
