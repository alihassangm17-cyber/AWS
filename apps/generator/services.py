"""Orchestration: load candidates (ORM) -> engine (pure) -> persisted paper snapshot."""
import random
import secrets
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.academics.models import Chapter, CurriculumSubject
from apps.audit.services import record
from apps.blueprints.services import blueprint_problems
from apps.papers import services as paper_services
from apps.papers.models import GeneratedPaper, GeneratedPaperQuestion
from apps.question_bank.models import Question
from apps.question_bank.services import build_snapshot

from .engine import diagnostics, solver
from .engine.candidates import Candidate, eligible_by_section, spec_from_dict
from .engine.validator import validate_selection


class GenerationError(Exception):
    def __init__(self, text, problems=None):
        super().__init__(text)
        self.text = text
        self.problems = problems or []


def D(v):
    return Decimal(str(v))


def load_candidates(institution, bp):
    """QuestionCandidateService: published/approved, institution-visible questions matching the blueprint."""
    codes = {c for s in bp["sections"] for c in s["qtypes"]}
    marks = {D(s["marks_per_question"]) for s in bp["sections"]}
    qs = (Question.objects.generator_pool(institution)
          .filter(curriculum_subject_id=bp["curriculum_subject"], chapter_id__in=bp["chapters"], language=bp.get("language", "EN"),
                  qtype__code__in=codes, marks__in=marks, current_version__isnull=False)
          .select_related("qtype"))
    if bp.get("topics"):
        qs = qs.filter(topic_id__in=bp["topics"])
    recent = set()
    if bp.get("reuse_policy") in ("PENALIZE", "EXCLUDE"):
        since = timezone.now() - timedelta(days=int(bp.get("reuse_window_days") or 90))
        recent = {str(i) for i in GeneratedPaperQuestion.objects.filter(
            section__paper__institution=institution, section__paper__created_at__gte=since, source_question__isnull=False
        ).values_list("source_question_id", flat=True)}
    return [Candidate(id=str(q.pk), code=q.code, qtype=q.qtype.code, marks=q.marks, difficulty=q.difficulty,
                      chapter_id=str(q.chapter_id), topic_id=str(q.topic_id) if q.topic_id else None,
                      passage_id=str(q.passage_id) if q.passage_id else None, recently_used=str(q.pk) in recent, dup_key=q.content_hash) for q in qs]


def chapter_names_for(bp):
    return {str(c.pk): str(c) for c in Chapter.objects.filter(pk__in=bp["chapters"])}


def availability(institution, bp):
    """Per-section eligible counts for the wizard's review step (no solving)."""
    spec = spec_from_dict(bp, chapter_names_for(bp))
    cands = load_candidates(institution, bp)
    elig = eligible_by_section(spec, cands)
    rows = [{"title": s.title, "required": s.displayed, "available": len(p), "ok": len(p) >= s.displayed} for s, p in zip(spec.sections, elig)]
    return rows, diagnostics.diagnose(spec, cands)


@transaction.atomic
def generate_paper(*, institution, user, bp, blueprint=None, seed=None, title=None):
    """PaperGenerationService. Raises ValidationError (bad blueprint) or GenerationError (cannot satisfy)."""
    problems = blueprint_problems(bp)
    if problems:
        raise ValidationError(problems)
    seed = int(seed) if seed not in (None, "") else secrets.randbits(31)
    names = chapter_names_for(bp)
    spec = spec_from_dict(bp, names)
    cands = load_candidates(institution, bp)
    result = solver.solve(spec, cands, seed=seed, time_limit=settings.GENERATOR_TIME_LIMIT_SECONDS, backend=settings.GENERATOR_SOLVER)
    if result.status in ("INFEASIBLE", "NOT_FOUND"):
        probs = diagnostics.diagnose(spec, cands)
        raise GenerationError(diagnostics.format_report(probs), probs)
    report = validate_selection(spec, result.selection)
    if report["status"] == "INVALID":  # never silently build an invalid paper
        raise GenerationError("The solver returned a selection that failed verification:\n" +
                              "\n".join(c["name"] + " " + c["detail"] for c in report["checks"] if not c["ok"] and c["level"] == "hard"))
    rng = random.Random(seed)
    by_id = {str(q.pk): q for q in Question.objects.filter(pk__in=[c.id for sec in result.selection for c in sec])
             .select_related("qtype", "chapter", "topic", "passage", "source", "current_version")
             .prefetch_related("current_version__options", "current_version__parts")}
    sections = []
    for s, sel in zip(spec.sections, result.selection):
        order = list(sel)
        rng.shuffle(order)
        sections.append({
            "id": None, "title": s.title, "instructions": bp["sections"][s.index].get("instructions", ""),
            "display_count": s.displayed, "attempt_count": s.attempt, "marks_per_question": str(s.marks),
            "questions": [{"uid": None, "marks": str(c.marks), "source_question_id": c.id,
                           "source_version_id": str(by_id[c.id].current_version_id), "is_custom": False,
                           "snapshot": build_snapshot(by_id[c.id])} for c in order]})
    import uuid as _uuid
    for s in sections:
        s["id"] = str(_uuid.uuid4())
        for q in s["questions"]:
            q["uid"] = str(_uuid.uuid4())
    snapshot_bp = dict(bp, chapter_names=names)
    cs = CurriculumSubject.objects.get(pk=bp["curriculum_subject"])
    design = paper_services.default_design_for(institution)
    paper = GeneratedPaper(
        institution=institution, blueprint=blueprint, curriculum_subject=cs, title=(title or bp.get("exam_title") or bp["name"])[:200],
        blueprint_snapshot=snapshot_bp, instructions=bp.get("instructions", ""), duration_minutes=int(bp.get("duration_minutes") or 60),
        total_marks=D(bp["total_marks"]), meta={"exam_date": "", "academic_year": "", "exam_code": ""}, design=design, seed=seed,
        generation_report={"solver": result.backend, "status": result.status, "verification": report, "candidates": len(cands)},
        created_by=user)
    paper.save()
    doc = paper_services.serialize(paper)
    doc.update(title=paper.title, sections=sections, blueprint=snapshot_bp, meta=paper.meta, instructions=paper.instructions)
    doc = paper_services.jsonable(doc)
    paper_services.restore(paper, doc)
    paper_services.revalidate(paper, doc)
    paper.save()
    paper_services.start_history(paper, doc, user, "Paper generated")
    record(user, "paper.generated", paper, institution=institution, seed=seed, solver=result.backend)
    return paper
