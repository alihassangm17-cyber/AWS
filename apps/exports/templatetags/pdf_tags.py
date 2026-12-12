from django import template

register = template.Library()


@register.filter
def cssstr(value):
    """Escape text for use inside a CSS string literal (also blocks </style> injection)."""
    s = str(value or "")
    s = s.replace("\\", "\\\\").replace('"', '\\"').replace("<", "\\3C ").replace(">", "\\3E ").replace("\n", " ").replace("\r", " ")
    return s


@register.filter
def times(value, n):
    try:
        return value * n
    except Exception:
        return ""
