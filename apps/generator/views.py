import re
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render

from apps.academics.models import Chapter, Topic
from apps.academics.services import enabled_offerings
from apps.blueprints.models import PaperBlueprint
from apps.blueprints.services import D, blueprint_problems, blueprint_to_dict, save_blueprint, totals
from apps.institutions.permissions import require_cap
from apps.question_bank.models import QuestionType

from . import services

STEPS = ["Academic details", "Chapters and topics", "Marks distribution", "Question types and difficulty",
         "Section configuration", "Review blueprint", "Generate paper"]
SESSION_KEY = "wizard_blueprint"


def _blank():
    return {"name": "", "exam_title": "", "curriculum_subject": "", "chapters": [], "topics": [], "total_marks": "50",
            "duration_minutes": 60, "language": "EN", "instructions": "", "difficulty": {"EASY": 30, "MEDIUM": 50, "HARD": 20},
            "difficulty_hard": False, "difficulty_tolerance": 15, "reuse_policy": "PENALIZE", "reuse_window_days": 90,
            "chapter_weights": [], "sections": [{"title": "Section A", "instructions": "", "qtypes": ["mcq"],
                                                 "marks_per_question": "1", "displayed": 10, "attempt": 10}], "blueprint_id": None}


def _parse_sections(post):
    idx = sorted({int(m.group(1)) for k in post for m in [re.match(r"sec_title_(\d+)$", k)] if m})
    out = []
    for i in idx:
        out.append({"title": post.get(f"sec_title_{i}", "").strip(), "instructions": post.get(f"sec_instr_{i}", "").strip(),
                    "qtypes": post.getlist(f"sec_qtypes_{i}"), "marks_per_question": post.get(f"sec_marks_{i}", "0").strip(),
                    "displayed": post.get(f"sec_disp_{i}", "0").strip(), "attempt": post.get(f"sec_att_{i}", "0").strip()})
    return out


def _apply_step(request, state, step):
    p = request.POST
    if step == 1:
        state.update(curriculum_subject=p.get("curriculum_subject", ""), exam_title=p.get("exam_title", "").strip(),
                     name=p.get("name", "").strip(), language=p.get("language", "EN"))
        if not state["curriculum_subject"] or not enabled_offerings().filter(pk=state["curriculum_subject"]).exists():
            return ["Select a class and subject."]
    elif step == 2:
        ids = p.getlist("chapters")
        valid = set(str(c) for c in Chapter.objects.filter(pk__in=ids, curriculum_subject_id=state["curriculum_subject"]).values_list("pk", flat=True))
        state["chapters"] = [i for i in ids if i in valid]
        tvalid = set(str(t) for t in Topic.objects.filter(pk__in=p.getlist("topics"), chapter_id__in=state["chapters"]).values_list("pk", flat=True))
        state["topics"] = list(tvalid)
        if not state["chapters"]:
            return ["Select at least one chapter."]
    elif step == 3:
        state.update(total_marks=p.get("total_marks", "").strip(), instructions=p.get("instructions", "").strip())
        try:
            state["duration_minutes"] = int(p.get("duration_minutes") or 0)
        except ValueError:
            return ["Duration must be a whole number of minutes."]
        weights = []
        for ch in state["chapters"]:
            pct = p.get(f"weight_{ch}", "").strip()
            if pct:
                weights.append({"chapter": ch, "percent": pct, "hard": p.get(f"hard_{ch}") == "on", "tolerance": int(p.get(f"tol_{ch}") or 10)})
        state["chapter_weights"] = weights
        if D(state["total_marks"]) <= 0:
            return ["Total marks must be greater than zero."]
    elif step == 4:
        dist = {k: p.get(f"diff_{k}", "").strip() for k in ("EASY", "MEDIUM", "HARD")}
        state["difficulty"] = {k: v for k, v in dist.items() if v != ""} if any(v for v in dist.values()) else {}
        state["difficulty_hard"] = p.get("difficulty_hard") == "on"
        state["difficulty_tolerance"] = int(p.get("difficulty_tolerance") or 15)
        state["reuse_policy"] = p.get("reuse_policy", "PENALIZE")
        state["reuse_window_days"] = int(p.get("reuse_window_days") or 90)
    elif step == 5:
        state["sections"] = _parse_sections(p)
    return []


@require_cap("papers.generate")
def wizard(request):
    inst = request.institution
    if request.GET.get("new"):
        request.session[SESSION_KEY] = _blank()
    if request.GET.get("blueprint"):
        bp = get_object_or_404(PaperBlueprint, pk=request.GET["blueprint"], institution=inst)
        d = blueprint_to_dict(bp)
        d["blueprint_id"] = str(bp.pk)
        request.session[SESSION_KEY] = d
    state = request.session.get(SESSION_KEY) or _blank()
    step = max(1, min(7, int(request.POST.get("step") or request.GET.get("step") or 1)))
    errors, gen_errors = [], None

    if request.method == "POST":
        action = request.POST.get("action", "next")
        if action != "generate":
            errors = _apply_step(request, state, step)
        request.session[SESSION_KEY] = state
        request.session.modified = True
        if action == "back":
            return redirect(f"{request.path}?step={max(1, step - 1)}")
        if action == "next" and not errors:
            return redirect(f"{request.path}?step={min(7, step + 1)}")
        if action == "generate":
            state["name"] = request.POST.get("name", state.get("name", "")).strip() or state.get("name", "")
            state["exam_title"] = request.POST.get("exam_title", state.get("exam_title", "")).strip()
            request.session[SESSION_KEY] = state
            try:
                bp_obj = None
                if request.POST.get("save_blueprint") == "on":
                    existing = PaperBlueprint.objects.filter(pk=state.get("blueprint_id"), institution=inst).first() if state.get("blueprint_id") else None
                    bp_obj = save_blueprint(institution=inst, user=request.user, data=state, instance=existing)
                    state["blueprint_id"] = str(bp_obj.pk)
                paper = services.generate_paper(institution=inst, user=request.user, bp=_for_generation(state), blueprint=bp_obj,
                                                seed=request.POST.get("seed"), title=state.get("exam_title"))
                request.session.pop(SESSION_KEY, None)
                messages.success(request, "Paper generated. Review and edit it below.")
                return redirect("papers:editor", pk=paper.pk)
            except ValidationError as exc:
                errors = exc.messages
            except services.GenerationError as exc:
                gen_errors = exc.text
            step = 7

    ctx = {"steps": list(enumerate(STEPS, 1)), "step": step, "state": state, "errors": errors, "gen_errors": gen_errors,
           "offerings": enabled_offerings(), "qtypes": QuestionType.objects.filter(is_active=True)}
    if step >= 2 and state.get("curriculum_subject"):
        chs = Chapter.objects.filter(curriculum_subject_id=state["curriculum_subject"]).prefetch_related("topics").order_by("number")
        wmap = {w["chapter"]: w for w in state.get("chapter_weights", [])}
        ctx["chapters"] = [{"c": c, "selected": str(c.pk) in state["chapters"], "w": wmap.get(str(c.pk))} for c in chs]
        ctx["selected_topics"] = set(state.get("topics", []))
    if step in (5, 6, 7):
        sections = state.get("sections", [])
        disp = sum((D(s.get("marks_per_question")) * int(s.get("displayed") or 0) for s in sections), Decimal(0))
        att = sum((D(s.get("marks_per_question")) * int(s.get("attempt") or 0) for s in sections), Decimal(0))
        ctx.update(displayed_marks=disp, attemptable_marks=att, sections_view=sections,
                   blank_section={"title": "", "instructions": "", "qtypes": [], "marks_per_question": "1", "displayed": 5, "attempt": 5})
    if step in (6, 7):
        probs = blueprint_problems(_for_generation(state))
        ctx["problems"] = probs
        if not probs:
            ctx["availability"], ctx["diagnostics"] = services.availability(inst, _for_generation(state))
    return render(request, "generator/wizard.html", ctx)


def _for_generation(state):
    d = dict(state)
    d["difficulty"] = {k: v for k, v in (state.get("difficulty") or {}).items() if str(v).strip() != ""}
    return d
