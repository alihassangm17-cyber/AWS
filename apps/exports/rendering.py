"""PDFExportService, part 1: build the render context and HTML.

The Paper Design Studio preview and every PDF use THIS module and the SAME templates
(templates/pdf/*.html), so the preview cannot drift from the export.
"""
import base64
from decimal import Decimal

from django.template.loader import render_to_string

from apps.branding.design import normalize_design
from apps.institutions.models import MediaAsset
from apps.papers import marking, services
from apps.question_bank import richtext

KINDS = ("question_paper", "answer_key", "marking_scheme", "assessment_sheet")
TITLES = {"question_paper": "Question Paper", "answer_key": "Answer Key", "marking_scheme": "Marking Scheme",
          "assessment_sheet": "Teacher Assessment Sheet"}


def _data_uri(asset):
    with asset.file.open("rb") as fh:
        return f"data:{asset.content_type};base64,{base64.b64encode(fh.read()).decode()}"


class AssetResolver:
    """Institution-scoped: an asset from another institution can never be embedded."""

    def __init__(self, institution):
        self.institution = institution
        self.cache = {}

    def __call__(self, asset_id):
        if not asset_id:
            return None
        if asset_id not in self.cache:
            try:
                a = MediaAsset.objects.filter(pk=asset_id, institution=self.institution).first()
            except Exception:
                a = None
            self.cache[asset_id] = _data_uri(a) if a else None
        return self.cache[asset_id]


def _qnode(n, q, qtotal):
    snap = q["snapshot"]
    opts = []
    for i, o in enumerate(snap.get("options") or []):
        opts.append({"letter": chr(65 + i), "content": o["content"], "correct": bool(o["is_correct"])})
    rubric = []
    if snap.get("marking_style") == "RUBRIC":
        for r in snap.get("rubric") or []:
            rubric.append({"criterion": r["criterion"], "weight": Decimal(str(r["weight"])),
                           "marks": (qtotal * Decimal(str(r["weight"])) / 100).quantize(Decimal("0.01"))})
    return {"n": n, "uid": q["uid"], "marks": qtotal, "snap": snap, "options": opts, "parts": snap.get("parts") or [], "rubric": rubric,
            "correct_letter": next((o["letter"] for o in opts if o["correct"]), ""),
            "correct_content": next((o["content"] for o in opts if o["correct"]), None)}


def build_context(*, institution, doc, design, identity, status, kind, preview=False, meta=None, total_marks=None, duration=None, class_name="", subject_name=""):
    design = normalize_design(design)
    resolver = AssetResolver(institution)
    totals = marking.paper_totals(doc)
    n = 0
    sections = []
    for s, t in zip(doc["sections"], totals["sections"]):
        qs = []
        for q in s["questions"]:
            n += 1
            qs.append(_qnode(n, q, marking.question_marks(q)))
        sections.append({"title": s["title"], "instructions": s.get("instructions", ""), "display_count": s["display_count"],
                         "attempt_count": s["attempt_count"], "totals": t, "questions": qs, "optional": t["optional"],
                         "first": qs[0]["n"] if qs else None, "last": qs[-1]["n"] if qs else None})
    meta = meta if meta is not None else doc.get("meta", {})
    wm = design["watermark"]
    wm_src = resolver(wm["asset_id"]) if wm["type"] == "image" else None
    logo = resolver(identity.get("logo_asset_id"))
    pos = design["logo_position"]
    right_src = resolver(design.get("logo_right_asset_id")) or (logo if pos == "BOTH" else None)
    left_logo = logo if pos in ("LEFT", "BOTH") else None
    center_logo = logo if pos == "CENTER" else None
    right_logo = (right_src if pos == "BOTH" else logo) if pos in ("RIGHT", "BOTH") else None
    return {
        "kind": kind, "doc_title": TITLES[kind], "preview": preview, "status": status, "design": design, "identity": identity,
        "meta": meta, "exam_title": doc["title"], "instructions": doc.get("instructions", ""), "duration": duration or doc["duration_minutes"],
        "total_marks": total_marks if total_marks is not None else doc["total_marks"], "class_name": class_name, "subject_name": subject_name,
        "sections": sections, "totals": totals, "asset_resolver": resolver, "left_logo": left_logo, "center_logo": center_logo, "right_logo": right_logo,
        "banner": resolver(design.get("banner_asset_id")), "wm_src": wm_src, "roll_range": range(design["roll_boxes"]),
        "attempt_total": totals["attemptable_marks"], "displayed_total": totals["displayed_marks"],
    }


def paper_context(paper, kind, preview=False):
    doc = services.serialize(paper)
    return build_context(
        institution=paper.institution, doc=doc, design=paper.design, identity=services.current_identity(paper), status=paper.status,
        kind=kind, preview=preview, class_name=paper.curriculum_subject.grade.name, subject_name=paper.curriculum_subject.subject.name)


def render_html(paper, kind, preview=False):
    if kind not in KINDS:
        raise ValueError(kind)
    return render_to_string(f"pdf/{kind}.html", paper_context(paper, kind, preview))
