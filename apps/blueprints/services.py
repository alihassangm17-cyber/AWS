"""Blueprint <-> plain dict conversion and validation (single definition of a blueprint's shape)."""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.academics.models import Chapter, CurriculumSubject, Topic
from apps.academics.services import enabled_offerings
from apps.audit.services import record
from apps.question_bank.models import QuestionType

from .models import BlueprintRule, BlueprintSection, PaperBlueprint

DIFFICULTIES = ("EASY", "MEDIUM", "HARD")


def D(v, default=Decimal(0)):
    try:
        return Decimal(str(v).strip())
    except (InvalidOperation, ValueError, TypeError):
        return default


def blueprint_to_dict(bp):
    return {
        "id": str(bp.pk), "name": bp.name, "exam_title": bp.exam_title, "curriculum_subject": str(bp.curriculum_subject_id),
        "chapters": [str(c) for c in bp.chapters.values_list("id", flat=True)],
        "topics": [str(t) for t in bp.topics.values_list("id", flat=True)],
        "total_marks": str(bp.total_marks), "duration_minutes": bp.duration_minutes, "language": bp.language,
        "instructions": bp.instructions, "difficulty": dict(bp.difficulty_distribution or {}), "difficulty_hard": bp.difficulty_hard,
        "difficulty_tolerance": bp.difficulty_tolerance, "reuse_policy": bp.reuse_policy, "reuse_window_days": bp.reuse_window_days,
        "chapter_weights": [{"chapter": str(r.chapter_id), "percent": str(r.value), "hard": r.is_hard, "tolerance": r.tolerance}
                            for r in bp.rules.all()],
        "sections": [{"title": s.title, "instructions": s.instructions, "qtypes": [t.code for t in s.qtypes.all()],
                      "marks_per_question": str(s.marks_per_question), "displayed": s.displayed_count, "attempt": s.attempt_count}
                     for s in bp.sections.prefetch_related("qtypes")],
    }


def totals(data):
    """(displayed_marks, attemptable_marks) of a blueprint dict."""
    disp = sum(D(s["marks_per_question"]) * int(s["displayed"]) for s in data.get("sections", []))
    att = sum(D(s["marks_per_question"]) * int(s["attempt"]) for s in data.get("sections", []))
    return disp, att


def blueprint_problems(data):
    """Structural validation of a blueprint dict. Returns a list of messages (empty = valid)."""
    out = []
    if not str(data.get("name", "")).strip():
        out.append("Blueprint name is required.")
    cs = CurriculumSubject.objects.filter(pk=data.get("curriculum_subject") or None, pk__in=enabled_offerings()).first() \
        if data.get("curriculum_subject") else None
    if not cs:
        out.append("Select a class and subject.")
    chapter_ids = data.get("chapters") or []
    if not chapter_ids:
        out.append("Select at least one chapter.")
    elif cs and Chapter.objects.filter(pk__in=chapter_ids, curriculum_subject=cs).count() != len(set(chapter_ids)):
        out.append("A selected chapter does not belong to the selected class and subject.")
    total = D(data.get("total_marks"), None)
    if total is None or total <= 0:
        out.append("Total marks must be greater than zero.")
    if not data.get("sections"):
        out.append("Add at least one section.")
    codes = set(QuestionType.objects.filter(is_active=True).values_list("code", flat=True))
    for i, s in enumerate(data.get("sections", []), 1):
        label = s.get("title") or f"Section {i}"
        if not str(s.get("title", "")).strip():
            out.append(f"Section {i} needs a title.")
        if not s.get("qtypes") or any(c not in codes for c in s["qtypes"]):
            out.append(f"{label}: choose at least one valid question type.")
        if D(s.get("marks_per_question")) <= 0:
            out.append(f"{label}: marks per question must be greater than zero.")
        try:
            disp, att = int(s.get("displayed")), int(s.get("attempt"))
        except (TypeError, ValueError):
            out.append(f"{label}: question counts must be whole numbers.")
            continue
        if disp < 1:
            out.append(f"{label}: at least one question must be displayed.")
        if att < 1 or att > disp:
            out.append(f"{label}: 'attempt' must be between 1 and the number displayed ({disp}).")
    if data.get("sections") and total and total > 0:
        try:
            _, att_marks = totals(data)
            if att_marks != total:
                out.append(f"Attemptable marks ({att_marks.normalize():f}) must equal total marks ({total.normalize():f}).")
        except (KeyError, ValueError, TypeError):
            pass
    dist = data.get("difficulty") or {}
    if dist:
        if any(k not in DIFFICULTIES for k in dist):
            out.append("Unknown difficulty level in distribution.")
        elif sum(D(v) for v in dist.values()) != 100:
            out.append("Difficulty distribution must total 100%.")
    weights = data.get("chapter_weights") or []
    if weights:
        if any(w["chapter"] not in chapter_ids for w in weights):
            out.append("Chapter weightage refers to a chapter that is not selected.")
        if sum(D(w["percent"]) for w in weights) > 100:
            out.append("Chapter weightage cannot exceed 100%.")
    return out


@transaction.atomic
def save_blueprint(*, institution, user, data, instance=None):
    problems = blueprint_problems(data)
    if problems:
        raise ValidationError(problems)
    name = data["name"].strip()
    clash = PaperBlueprint.objects.filter(institution=institution, name=name)
    if instance:
        clash = clash.exclude(pk=instance.pk)
    if clash.exists():
        raise ValidationError(f"A blueprint named '{name}' already exists.")
    cs = CurriculumSubject.objects.get(pk=data["curriculum_subject"])
    bp = instance or PaperBlueprint(institution=institution, created_by=user)
    if bp.institution_id != institution.pk:
        raise ValidationError("Blueprint belongs to another institution.")
    bp.name, bp.exam_title, bp.curriculum_subject = name, data.get("exam_title", ""), cs
    bp.total_marks, bp.duration_minutes = D(data["total_marks"]), int(data.get("duration_minutes") or 60)
    bp.language, bp.instructions = data.get("language", "EN"), data.get("instructions", "")
    bp.difficulty_distribution = {k: float(D(v)) for k, v in (data.get("difficulty") or {}).items()}
    bp.difficulty_hard = bool(data.get("difficulty_hard"))
    bp.difficulty_tolerance = int(data.get("difficulty_tolerance") or 15)
    bp.reuse_policy, bp.reuse_window_days = data.get("reuse_policy", "PENALIZE"), int(data.get("reuse_window_days") or 90)
    bp.save()
    bp.chapters.set(Chapter.objects.filter(pk__in=data["chapters"]))
    bp.topics.set(Topic.objects.filter(pk__in=data.get("topics") or [], chapter__in=data["chapters"]))
    bp.rules.all().delete()
    for w in data.get("chapter_weights") or []:
        BlueprintRule.objects.create(blueprint=bp, chapter_id=w["chapter"], value=D(w["percent"]),
                                     is_hard=bool(w.get("hard")), tolerance=int(w.get("tolerance") or 10))
    bp.sections.all().delete()
    types = {t.code: t for t in QuestionType.objects.all()}
    for i, s in enumerate(data["sections"]):
        sec = BlueprintSection.objects.create(blueprint=bp, order=i, title=s["title"].strip(), instructions=s.get("instructions", ""),
                                              marks_per_question=D(s["marks_per_question"]), displayed_count=int(s["displayed"]),
                                              attempt_count=int(s["attempt"]))
        sec.qtypes.set([types[c] for c in s["qtypes"]])
    record(user, "blueprint.saved", bp, institution=institution)
    return bp
