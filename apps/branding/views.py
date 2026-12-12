import copy

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.services import record
from apps.exports import rendering
from apps.institutions.models import AssetKind
from apps.institutions.permissions import require_cap
from apps.institutions.services import store_image_asset
from apps.papers import services as paper_services
from apps.papers.models import GeneratedPaper

from . import design as dz
from .models import PaperDesignProfile
from .services import build_identity, ensure_default_profiles, get_branding, validated_design

SAMPLE_DOC = {
    "title": "Sample Examination", "duration_minutes": 60, "total_marks": "10", "instructions": "Attempt all questions.", "meta": {
        "exam_date": "", "academic_year": "2026-27", "exam_code": "SAMPLE-01"},
    "sections": [{"id": "s1", "title": "Section A", "instructions": "Choose the correct option.", "display_count": 2, "attempt_count": 2,
                  "marks_per_question": "1", "questions": [
        {"uid": "q1", "marks": "1", "snapshot": {"content": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "This is a sample question used for design previews."}]}]},
                                                  "options": [{"id": "a", "content": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Option one"}]}]}, "is_correct": True},
                                                              {"id": "b", "content": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Option two"}]}]}, "is_correct": False}],
                                                  "parts": [], "marking_style": "KEY"}},
        {"uid": "q2", "marks": "1", "snapshot": {"content": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "A second sample question."}]}]},
                                                  "options": [], "parts": [], "marking_style": "EXPECTED", "answer": None}}]}],
}


def design_from_post(p):
    c = lambda k: p.get(k) == "on"  # noqa: E731
    return {
        "template": p.get("template", "CLASSIC"), "institution_name_override": p.get("institution_name_override", ""),
        "tagline_override": p.get("tagline_override", ""), "logo_asset_id": p.get("logo_asset_id") or None,
        "logo_right_asset_id": p.get("logo_right_asset_id") or None, "banner_asset_id": p.get("banner_asset_id") or None,
        "hide_logo": c("hide_logo"), "logo_position": p.get("logo_position"), "logo_size_px": p.get("logo_size_px"),
        "show_institution_name": c("show_institution_name"), "institution_name_size": p.get("institution_name_size"),
        "header_align": p.get("header_align"), "header_bg": p.get("header_bg"), "header_color": p.get("header_color"),
        "accent": p.get("accent"), "top_border": p.get("top_border"), "separator": c("separator"),
        "header_spacing": p.get("header_spacing"), "header_text": p.get("header_text", ""), "font_size": p.get("font_size"),
        "roll_style": p.get("roll_style"), "roll_boxes": p.get("roll_boxes"),
        "show_fields": {k: c(f"show_{k}") for k in dz.DEFAULTS["show_fields"]},
        "running_header": {"enabled": c("rh_enabled"), "text": p.get("rh_text", "")},
        "footer": {"contact": c("f_contact"), "website": c("f_website"), "text": p.get("f_text", ""), "page_number": c("f_page_number"),
                   "exam_code": c("f_exam_code"), "confidentiality": p.get("f_confidentiality", "")},
        "watermark": {"type": p.get("wm_type"), "text": p.get("wm_text", ""), "asset_id": p.get("wm_asset_id") or None,
                      "opacity": p.get("wm_opacity"), "size": p.get("wm_size"), "rotation": p.get("wm_rotation"),
                      "position": p.get("wm_position"), "pages": p.get("wm_pages")},
    }


def _target(request, paper_id=None, profile_id=None):
    if paper_id:
        paper = get_object_or_404(GeneratedPaper, pk=paper_id, institution=request.institution)
        if paper.is_final:
            raise PermissionDenied("This paper is finalized; its design is frozen. Create a revision to change it.")
        return paper, None
    profile = get_object_or_404(PaperDesignProfile, pk=profile_id, institution=request.institution)
    return None, profile


def _preview_html(request, paper, profile, cfg, kind="question_paper"):
    inst = request.institution
    if paper:
        paper_copy = copy.copy(paper)
        paper_copy.design = cfg
        return rendering.render_html(paper_copy, kind, preview=True)
    latest = GeneratedPaper.objects.filter(institution=inst).order_by("-updated_at").first()
    ctx_args = dict(institution=inst, design=cfg, identity=build_identity(inst, cfg), status="DRAFT", kind=kind, preview=True)
    from django.template.loader import render_to_string
    if latest:
        doc = paper_services.serialize(latest)
        ctx = rendering.build_context(doc=doc, class_name=latest.curriculum_subject.grade.name,
                                      subject_name=latest.curriculum_subject.subject.name, **ctx_args)
    else:
        ctx = rendering.build_context(doc=SAMPLE_DOC, class_name="Class 9", subject_name="English", **ctx_args)
    return render_to_string(f"pdf/{kind}.html", ctx)


@require_cap("design.manage")
def studio_index(request):
    ensure_default_profiles(request.institution)
    branding = get_branding(request.institution)
    return render(request, "branding/index.html", {
        "profiles": PaperDesignProfile.objects.filter(institution=request.institution),
        "papers": GeneratedPaper.objects.filter(institution=request.institution, status="DRAFT")[:20], "default_id": branding.default_design_id})


@require_cap("design.manage")
def studio(request, paper_id=None, profile_id=None):
    paper, profile = _target(request, paper_id, profile_id)
    inst = request.institution
    current = paper.design if paper else {**(profile.config or {}), "template": profile.template}
    cfg = dz.normalize_design(current)
    if request.method == "POST":
        action = request.POST.get("action", "save")
        raw = design_from_post(request.POST)
        if action == "preset":
            raw = dz.preset_for(request.POST.get("template", "CLASSIC"))
        try:
            cfg = validated_design(inst, raw)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            cfg = dz.normalize_design(current)
        else:
            if action == "preview":
                html = _preview_html(request, paper, profile, cfg, request.POST.get("kind", "question_paper"))
                return render(request, "branding/_preview.html", {"html": html})
            if paper:
                paper.design = cfg
                paper.save(update_fields=["design", "updated_at"])
                record(request.user, "paper.design_updated", paper, institution=inst)
            else:
                profile.config, profile.template = cfg, cfg["template"]
                profile.save()
                record(request.user, "design.profile_updated", profile, institution=inst)
            if action == "save_as_profile" and paper:
                name = request.POST.get("profile_name", "").strip()
                if name:
                    PaperDesignProfile.objects.update_or_create(institution=inst, name=name[:120], defaults={"template": cfg["template"], "config": cfg})
                    messages.success(request, f"Saved design profile '{name}'.")
            else:
                messages.success(request, "Design saved.")
            return redirect(request.path)
    from apps.institutions.models import MediaAsset
    ctx = {"paper": paper, "profile": profile, "cfg": cfg, "html": _preview_html(request, paper, profile, cfg),
           "assets": MediaAsset.objects.filter(institution=inst).exclude(kind="QUESTION_IMAGE"), "dz": dz,
           "show_field_names": list(dz.DEFAULTS["show_fields"]), "branding": get_branding(inst)}
    return render(request, "branding/studio.html", ctx)


@require_cap("design.manage")
@require_POST
def upload(request):
    kind = {"logo": AssetKind.LOGO, "banner": AssetKind.BANNER, "watermark": AssetKind.WATERMARK}.get(request.POST.get("kind"))
    f = request.FILES.get("image")
    if not kind or not f:
        return JsonResponse({"error": "Missing file."}, status=400)
    try:
        a = store_image_asset(institution=request.institution, uploaded_file=f, kind=kind, user=request.user)
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    return JsonResponse({"asset_id": str(a.pk)})


@require_cap("design.manage")
@require_POST
def set_default(request, profile_id):
    profile = get_object_or_404(PaperDesignProfile, pk=profile_id, institution=request.institution)
    b = get_branding(request.institution)
    b.default_design = profile
    b.save(update_fields=["default_design"])
    messages.success(request, f"'{profile.name}' is now the default design for new papers.")
    return redirect("branding:studio")
