"""Design configuration schema: defaults, normalisation and template presets.

Every paper design (profile or per-paper) is normalised through `normalize_design`,
so rendering never sees unvalidated values.
"""
import copy
import re

TEMPLATES = ("CLASSIC", "MODERN", "BOARD")
LOGO_POSITIONS = ("LEFT", "RIGHT", "CENTER", "BOTH")
BORDERS = ("none", "solid", "double", "thick")
ALIGNS = ("left", "center", "right")
WM_TYPES = ("none", "text", "image")
WM_POSITIONS = ("center", "top", "bottom")
WM_PAGES = ("all", "first")
ROLL_STYLES = ("boxes", "line")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULTS = {
    "template": "CLASSIC",
    "institution_name_override": "",
    "tagline_override": "",
    "logo_asset_id": None,          # None -> institution logo
    "logo_right_asset_id": None,    # used with BOTH
    "hide_logo": False,
    "logo_position": "LEFT",
    "logo_size_px": 72,
    "banner_asset_id": None,
    "show_institution_name": True,
    "institution_name_size": 22,
    "header_align": "center",
    "header_bg": "#ffffff",
    "header_color": "#111111",
    "accent": "#1f3a8a",
    "top_border": "solid",
    "separator": True,
    "header_spacing": 8,
    "header_text": "",
    "font_size": 12,
    "show_fields": {
        "exam_title": True, "class": True, "subject": True, "date": True, "academic_year": True,
        "student_name": True, "roll_no": True, "section": True, "total_marks": True, "duration": True,
    },
    "roll_style": "boxes",
    "roll_boxes": 8,
    "running_header": {"enabled": True, "text": ""},
    "footer": {
        "contact": True, "website": True, "text": "", "page_number": True,
        "exam_code": True, "confidentiality": "",
    },
    "watermark": {
        "type": "none", "text": "", "asset_id": None, "opacity": 0.08, "size": 60,
        "rotation": -30, "position": "center", "pages": "all",
    },
}

# Presets applied when the user picks a template (they remain customisable afterwards).
PRESETS = {
    "CLASSIC": {"header_align": "center", "top_border": "solid", "separator": True, "accent": "#111111", "institution_name_size": 22},
    "MODERN": {"header_align": "left", "logo_position": "LEFT", "top_border": "thick", "separator": False,
               "accent": "#0f766e", "header_bg": "#f1f5f9", "institution_name_size": 24},
    "BOARD": {"header_align": "center", "logo_position": "BOTH", "top_border": "double", "separator": True,
              "accent": "#111111", "institution_name_size": 20, "roll_style": "boxes"},
}


def _bool(v):
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "on", "yes"}
    return bool(v)


def _choice(v, allowed, default):
    return v if v in allowed else default


def _num(v, lo, hi, default, cast=float):
    try:
        return max(lo, min(hi, cast(v)))
    except (TypeError, ValueError):
        return default


def _color(v, default):
    return v if isinstance(v, str) and _COLOR.match(v) else default


def _asset(v):
    return str(v) if v else None


def _text(v, n=250):
    return str(v or "")[:n].strip()


def preset_for(template):
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(PRESETS.get(template, {}))
    cfg["template"] = _choice(template, TEMPLATES, "CLASSIC")
    return cfg


def normalize_design(raw):
    raw = raw if isinstance(raw, dict) else {}
    template = _choice(raw.get("template"), TEMPLATES, "CLASSIC")
    base = preset_for(template)
    out = copy.deepcopy(base)

    def get(key):
        return raw.get(key, base[key])

    out["institution_name_override"] = _text(get("institution_name_override"), 200)
    out["tagline_override"] = _text(get("tagline_override"), 200)
    out["logo_asset_id"] = _asset(get("logo_asset_id"))
    out["logo_right_asset_id"] = _asset(get("logo_right_asset_id"))
    out["banner_asset_id"] = _asset(get("banner_asset_id"))
    out["hide_logo"] = _bool(get("hide_logo"))
    out["logo_position"] = _choice(get("logo_position"), LOGO_POSITIONS, base["logo_position"])
    out["logo_size_px"] = _num(get("logo_size_px"), 24, 200, base["logo_size_px"], int)
    out["show_institution_name"] = _bool(get("show_institution_name"))
    out["institution_name_size"] = _num(get("institution_name_size"), 12, 40, base["institution_name_size"], int)
    out["header_align"] = _choice(get("header_align"), ALIGNS, base["header_align"])
    out["header_bg"] = _color(get("header_bg"), base["header_bg"])
    out["header_color"] = _color(get("header_color"), base["header_color"])
    out["accent"] = _color(get("accent"), base["accent"])
    out["top_border"] = _choice(get("top_border"), BORDERS, base["top_border"])
    out["separator"] = _bool(get("separator"))
    out["header_spacing"] = _num(get("header_spacing"), 0, 40, base["header_spacing"], int)
    out["header_text"] = _text(get("header_text"))
    out["font_size"] = _num(get("font_size"), 9, 16, base["font_size"], int)
    out["roll_style"] = _choice(get("roll_style"), ROLL_STYLES, base["roll_style"])
    out["roll_boxes"] = _num(get("roll_boxes"), 4, 12, base["roll_boxes"], int)

    sf = get("show_fields") if isinstance(get("show_fields"), dict) else {}
    out["show_fields"] = {k: _bool(sf.get(k, v)) for k, v in DEFAULTS["show_fields"].items()}

    rh = get("running_header") if isinstance(get("running_header"), dict) else {}
    out["running_header"] = {"enabled": _bool(rh.get("enabled", True)), "text": _text(rh.get("text"), 120)}

    ft = get("footer") if isinstance(get("footer"), dict) else {}
    d = DEFAULTS["footer"]
    out["footer"] = {
        "contact": _bool(ft.get("contact", d["contact"])), "website": _bool(ft.get("website", d["website"])),
        "text": _text(ft.get("text")), "page_number": _bool(ft.get("page_number", d["page_number"])),
        "exam_code": _bool(ft.get("exam_code", d["exam_code"])), "confidentiality": _text(ft.get("confidentiality"), 160),
    }

    wm = get("watermark") if isinstance(get("watermark"), dict) else {}
    d = DEFAULTS["watermark"]
    out["watermark"] = {
        "type": _choice(wm.get("type"), WM_TYPES, "none"), "text": _text(wm.get("text"), 60),
        "asset_id": _asset(wm.get("asset_id")),
        "opacity": _num(wm.get("opacity", d["opacity"]), 0.02, 0.6, d["opacity"]),
        "size": _num(wm.get("size", d["size"]), 10, 100, d["size"], int),
        "rotation": _num(wm.get("rotation", d["rotation"]), -90, 90, d["rotation"], int),
        "position": _choice(wm.get("position"), WM_POSITIONS, "center"),
        "pages": _choice(wm.get("pages"), WM_PAGES, "all"),
    }
    return out


def asset_ids(cfg):
    """All asset ids referenced by a normalised design (for ownership checks)."""
    ids = {cfg.get("logo_asset_id"), cfg.get("logo_right_asset_id"), cfg.get("banner_asset_id"),
           cfg["watermark"].get("asset_id")}
    return {i for i in ids if i}
