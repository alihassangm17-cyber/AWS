"""Paper state, history (undo/redo), revisions and finalization."""
import hashlib
import json
import uuid
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.branding.services import build_identity, default_design_config

from .models import (GeneratedPaper, GeneratedPaperQuestion, GeneratedPaperSection, PaperEditEvent, PaperStatus)
from .validation import validate_paper


def _json_default(o):
    if isinstance(o, Decimal):
        return str(o)
    raise TypeError(type(o))


def jsonable(doc):
    return json.loads(json.dumps(doc, default=_json_default))


# ----------------------------------------------------------------- serialise / restore
def serialize(paper):
    sections = []
    for s in paper.sections.order_by("order").prefetch_related("questions"):
        sections.append({
            "id": str(s.pk), "title": s.title, "instructions": s.instructions, "display_count": s.display_count,
            "attempt_count": s.attempt_count, "marks_per_question": str(s.marks_per_question) if s.marks_per_question is not None else None,
            "questions": [{"uid": str(q.pk), "marks": str(q.marks), "source_question_id": str(q.source_question_id) if q.source_question_id else None,
                           "source_version_id": str(q.source_version_id) if q.source_version_id else None,
                           "is_custom": q.is_custom, "snapshot": q.snapshot} for q in s.questions.order_by("order")]})
    return {"title": paper.title, "duration_minutes": paper.duration_minutes, "total_marks": str(paper.total_marks),
            "instructions": paper.instructions, "meta": paper.meta, "blueprint": paper.blueprint_snapshot, "sections": sections}


def restore(paper, doc):
    """Rewrite a paper's rows from a document. Callers must be inside a transaction."""
    paper.title = doc["title"][:200]
    paper.duration_minutes = int(doc["duration_minutes"])
    paper.total_marks = Decimal(str(doc["total_marks"]))
    paper.instructions = doc.get("instructions", "")
    paper.meta = doc.get("meta", {})
    paper.blueprint_snapshot = doc.get("blueprint", {})
    paper.sections.all().delete()
    for i, s in enumerate(doc["sections"]):
        sec = GeneratedPaperSection.objects.create(
            id=s.get("id") or uuid.uuid4(), paper=paper, order=i, title=s["title"][:120], instructions=s.get("instructions", "")[:400],
            display_count=int(s["display_count"]), attempt_count=int(s["attempt_count"]),
            marks_per_question=Decimal(s["marks_per_question"]) if s.get("marks_per_question") else None)
        GeneratedPaperQuestion.objects.bulk_create([
            GeneratedPaperQuestion(id=q.get("uid") or uuid.uuid4(), section=sec, order=j,
                                   source_question_id=q.get("source_question_id"), source_version_id=q.get("source_version_id"),
                                   marks=Decimal(str(q["marks"])), snapshot=q["snapshot"], is_custom=bool(q.get("is_custom")))
            for j, q in enumerate(s["questions"])])


def revalidate(paper, doc):
    report = validate_paper(doc)
    paper.validation_report = report
    paper.validation_state = report["state"]
    return report


# ----------------------------------------------------------------- history
def assert_editable(paper):
    if paper.status == PaperStatus.FINAL:
        raise PermissionDenied("This paper is finalized. Create a new revision to edit it.")


@transaction.atomic
def commit(paper, doc, *, actor, action, summary=""):
    """Persist `doc` as the new paper state and append it to history (dropping any redo branch)."""
    doc = jsonable(doc)
    restore(paper, doc)
    revalidate(paper, doc)
    PaperEditEvent.objects.filter(paper=paper, seq__gt=paper.history_pointer).delete()
    seq = paper.history_pointer + 1
    PaperEditEvent.objects.create(paper=paper, seq=seq, action=action, summary=summary[:300], state=doc, actor=actor)
    paper.history_pointer = seq
    paper.save()
    return doc


@transaction.atomic
def start_history(paper, doc, actor, summary="Paper created"):
    PaperEditEvent.objects.create(paper=paper, seq=0, action="create", summary=summary, state=jsonable(doc), actor=actor)
    paper.history_pointer = 0
    paper.save(update_fields=["history_pointer"])


def _move_pointer(paper, delta, actor, action):
    assert_editable(paper)
    target = paper.history_pointer + delta
    ev = PaperEditEvent.objects.filter(paper=paper, seq=target).first()
    if ev is None or target < 0:
        raise ValidationError(f"Nothing to {action}.")
    restore(paper, ev.state)
    revalidate(paper, ev.state)
    paper.history_pointer = target
    paper.save()
    record(actor, f"paper.{action}", paper, institution=paper.institution)
    return ev.state


@transaction.atomic
def undo(paper, actor):
    return _move_pointer(paper, -1, actor, "undo")


@transaction.atomic
def redo(paper, actor):
    return _move_pointer(paper, +1, actor, "redo")


def can_undo(paper):
    return paper.history_pointer > 0


def can_redo(paper):
    return PaperEditEvent.objects.filter(paper=paper, seq=paper.history_pointer + 1).exists()


# ----------------------------------------------------------------- design / identity
def current_identity(paper):
    """Frozen identity for finalized papers; live identity for drafts (so previews reflect edits)."""
    if paper.is_final and paper.institution_snapshot:
        return paper.institution_snapshot
    return build_identity(paper.institution, paper.design)


# ----------------------------------------------------------------- finalization & revisions
def content_digest(paper, doc):
    blob = json.dumps({"doc": doc, "design": paper.design, "identity": paper.institution_snapshot}, sort_keys=True, default=_json_default)
    return hashlib.sha256(blob.encode()).hexdigest()


@transaction.atomic
def finalize(paper, user):
    paper = GeneratedPaper.objects.select_for_update().get(pk=paper.pk)
    assert_editable(paper)
    doc = serialize(paper)
    report = revalidate(paper, doc)
    if report["state"] == "INVALID":
        paper.save(update_fields=["validation_report", "validation_state"])
        raise ValidationError([i["message"] for i in report["issues"] if i["level"] == "INVALID"])
    paper.institution_snapshot = build_identity(paper.institution, paper.design)
    paper.status = PaperStatus.FINAL
    paper.finalized_by, paper.finalized_at = user, timezone.now()
    paper.content_hash = content_digest(paper, jsonable(doc))
    paper.save()
    record(user, "paper.finalized", paper, institution=paper.institution, revision=paper.revision_number)
    return paper


@transaction.atomic
def create_revision(paper, user):
    if not paper.is_final:
        raise ValidationError("Only finalized papers need a new revision; this draft is already editable.")
    if GeneratedPaper.objects.filter(lineage=paper.lineage, status=PaperStatus.DRAFT).exists():
        raise ValidationError("A draft revision of this paper already exists.")
    latest = GeneratedPaper.objects.filter(lineage=paper.lineage).order_by("-revision_number").first()
    doc = serialize(paper)
    # fresh ids so the two revisions never share rows
    for s in doc["sections"]:
        s["id"] = str(uuid.uuid4())
        for q in s["questions"]:
            q["uid"] = str(uuid.uuid4())
    new = GeneratedPaper(
        institution=paper.institution, blueprint=paper.blueprint, curriculum_subject=paper.curriculum_subject, title=paper.title,
        lineage=paper.lineage, revision_number=latest.revision_number + 1, parent=paper, total_marks=paper.total_marks,
        design=paper.design, seed=paper.seed, created_by=user, status=PaperStatus.DRAFT)
    new.save()
    restore(new, doc)
    revalidate(new, doc)
    new.save()
    start_history(new, doc, user, f"Revision {new.revision_number} created from revision {paper.revision_number}")
    record(user, "paper.revision_created", new, institution=paper.institution)
    return new


def default_design_for(institution):
    return default_design_config(institution)
