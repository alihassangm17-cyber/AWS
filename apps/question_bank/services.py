import difflib
import hashlib
import re
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.audit.services import record
from apps.institutions.permissions import request_can, role_has

from . import richtext
from .models import (Passage, Question, QuestionBank, QuestionOption, QuestionPart, QuestionReview,
                     QuestionType, QuestionVersion, Status)
from .validation import ERROR, content_problems, default_rubric

# --------------------------------------------------------------------- reference data
QUESTION_TYPES = [
    # code, name, uses_options, allows_parts, marking_style, default_marks
    ("mcq", "Multiple Choice (MCQ)", True, False, "KEY", 1),
    ("true_false", "True / False", True, False, "KEY", 1),
    ("short", "Short Answer", False, False, "EXPECTED", 2),
    ("long", "Long Answer", False, True, "EXPECTED", 5),
    ("comprehension", "Comprehension", False, True, "EXPECTED", 10),
    ("grammar", "Grammar", False, False, "EXPECTED", 1),
    ("fill_blank", "Fill in the Blanks", False, False, "EXPECTED", 1),
    ("vocabulary", "Vocabulary and Meanings", False, False, "EXPECTED", 1),
    ("synonym_antonym", "Synonyms and Antonyms", False, False, "EXPECTED", 1),
    ("sentence_correction", "Sentence Correction", False, False, "EXPECTED", 1),
    ("sentence_transformation", "Sentence Transformation", False, False, "EXPECTED", 2),
    ("parts_of_speech", "Parts of Speech", False, False, "EXPECTED", 1),
    ("tenses", "Tenses", False, False, "EXPECTED", 1),
    ("active_passive", "Active and Passive Voice", False, False, "EXPECTED", 1),
    ("direct_indirect", "Direct and Indirect Speech", False, False, "EXPECTED", 1),
    ("translation", "Translation", False, False, "EXPECTED", 2),
    ("essay", "Essay Writing", False, False, "RUBRIC", 10),
    ("paragraph", "Paragraph Writing", False, False, "RUBRIC", 5),
    ("letter", "Letter Writing", False, False, "RUBRIC", 8),
    ("application", "Application Writing", False, False, "RUBRIC", 8),
    ("summary", "Summary Writing", False, False, "RUBRIC", 5),
]


def ensure_question_types():
    for i, (code, name, opts, parts, style, marks) in enumerate(QUESTION_TYPES):
        QuestionType.objects.get_or_create(code=code, defaults=dict(
            name=name, uses_options=opts, allows_parts=parts, marking_style=style, default_marks=marks, order=i))


def private_bank(institution) -> QuestionBank:
    bank, _ = QuestionBank.objects.get_or_create(institution=institution, name=f"{institution.name} Question Bank")
    return bank


def shared_bank() -> QuestionBank:
    bank = QuestionBank.objects.filter(institution__isnull=True, name="Platform Shared Bank").first()
    return bank or QuestionBank.objects.create(institution=None, name="Platform Shared Bank")


# --------------------------------------------------------------------- text helpers
def normalize_text(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (text or "").lower())).strip()


def search_text_for(content, options=()):
    parts = [richtext.plain_text(content)] + [richtext.plain_text(o["content"]) for o in options]
    return normalize_text(" ".join(parts))


def hash_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def find_duplicates(institution, curriculum_subject, qtype, search_text, exclude_id=None, limit=5):
    """Exact (hash) and near (similarity >= 0.9) duplicates within visible questions."""
    if not search_text:
        return []
    h = hash_text(search_text)
    qs = Question.objects.visible_to(institution).exclude(status=Status.ARCHIVED)
    if exclude_id:
        qs = qs.exclude(pk=exclude_id)
    found = list(qs.filter(content_hash=h)[:limit])
    seen = {q.pk for q in found}
    pool = qs.filter(curriculum_subject=curriculum_subject, qtype=qtype).exclude(pk__in=seen).only("id", "code", "search_text")[:400]
    for q in pool:
        if q.search_text and difflib.SequenceMatcher(None, search_text, q.search_text, autojunk=False).ratio() >= 0.9:
            found.append(q)
        if len(found) >= limit:
            break
    return found


# --------------------------------------------------------------------- payload
def payload_problems(qtype, payload, *, require_answer=True):
    data = dict(payload, uses_options=qtype.uses_options, allows_parts=qtype.allows_parts,
                marking_style=qtype.marking_style, type_code=qtype.code)
    return [m for lvl, m in content_problems(data, require_answer=require_answer) if lvl == ERROR]


def _clean_payload(qtype, payload):
    p = dict(payload)
    p["content"] = richtext.sanitize_doc(p.get("content"))
    p["answer"] = richtext.sanitize_doc(p["answer"]) if p.get("answer") else None
    p["explanation"] = richtext.sanitize_doc(p["explanation"]) if p.get("explanation") else None
    p["options"] = [{"content": richtext.sanitize_doc(o["content"]), "is_correct": bool(o.get("is_correct"))} for o in p.get("options") or []]
    p["parts"] = [{"label": o.get("label", ""), "content": richtext.sanitize_doc(o["content"]), "marks": Decimal(str(o["marks"])),
                   "answer": richtext.sanitize_doc(o["answer"]) if o.get("answer") else None} for o in p.get("parts") or []]
    p["marks"] = Decimal(str(p["marks"]))
    if qtype.marking_style == "RUBRIC" and not p.get("rubric"):
        p["rubric"] = default_rubric(qtype.code)
    p["rubric"] = p.get("rubric") or []
    return p


def _write_version(question, number, payload, user, note=""):
    v = QuestionVersion.objects.create(
        question=question, number=number, content=payload["content"], answer=payload["answer"],
        explanation=payload["explanation"], rubric=payload["rubric"], marks=payload["marks"], created_by=user, change_note=note)
    QuestionOption.objects.bulk_create([QuestionOption(version=v, order=i, content=o["content"], is_correct=o["is_correct"])
                                        for i, o in enumerate(payload["options"])])
    QuestionPart.objects.bulk_create([QuestionPart(version=v, order=i, label=p["label"] or chr(97 + i), content=p["content"],
                                                   marks=p["marks"], answer=p["answer"]) for i, p in enumerate(payload["parts"])])
    return v


def _next_code(bank):
    n = Question.objects.filter(bank=bank).count() + 1
    while Question.objects.filter(bank=bank, code=f"Q{n:05d}").exists():
        n += 1
    return f"Q{n:05d}"


@transaction.atomic
def create_question(*, user, institution, qtype, payload, chapter, topic=None, outcome=None, difficulty="MEDIUM",
                    cognitive_level="UNDERSTAND", language="EN", provenance="ORIGINAL", rights_status="ORIGINAL",
                    source=None, source_note="", passage=None, code=None, bank=None, status=Status.DRAFT):
    bank = bank or private_bank(institution)
    if bank.institution_id != getattr(institution, "pk", None) and not (bank.is_shared and user.is_platform_admin):
        raise PermissionDenied
    if chapter.curriculum_subject.subject.is_enabled is False:
        raise ValidationError("This subject is not enabled.")
    if passage is not None and passage.bank_id != bank.id:
        raise ValidationError("Passage belongs to a different bank.")
    p = _clean_payload(qtype, payload)
    problems = payload_problems(qtype, p)
    if problems:
        raise ValidationError(problems)
    code = (code or "").strip() or _next_code(bank)
    if Question.objects.filter(bank=bank, code=code).exists():
        raise ValidationError(f"Question code {code} already exists.")
    st = search_text_for(p["content"], p["options"])
    q = Question.objects.create(
        code=code, bank=bank, curriculum_subject=chapter.curriculum_subject, chapter=chapter, topic=topic, outcome=outcome,
        qtype=qtype, difficulty=difficulty, cognitive_level=cognitive_level, marks=p["marks"], language=language,
        status=status, provenance=provenance, rights_status=rights_status, source=source, source_note=source_note,
        passage=passage, created_by=user, search_text=st, content_hash=hash_text(st))
    v = _write_version(q, 1, p, user, "Initial version")
    q.current_version = v
    q.save(update_fields=["current_version"])
    record(user, "question.created", q, institution=institution)
    return q


@transaction.atomic
def update_question(*, user, institution, question, qtype, payload, meta, note=""):
    """Edit = new immutable version. Approved/published/in-review questions return to DRAFT."""
    if question.bank.institution_id != institution.pk:
        raise PermissionDenied
    p = _clean_payload(qtype, payload)
    problems = payload_problems(qtype, p)
    if problems:
        raise ValidationError(problems)
    for f in ("chapter", "topic", "outcome", "difficulty", "cognitive_level", "language", "source_note", "passage", "source",
              "rights_status"):
        if f in meta:
            setattr(question, f, meta[f])
    question.curriculum_subject = question.chapter.curriculum_subject
    question.qtype = qtype
    question.marks = p["marks"]
    question.search_text = search_text_for(p["content"], p["options"])
    question.content_hash = hash_text(question.search_text)
    prior = question.status
    if prior in (Status.APPROVED, Status.PUBLISHED, Status.IN_REVIEW):
        question.status = Status.DRAFT
        QuestionReview.objects.create(question=question, reviewer=user, from_status=prior, to_status=Status.DRAFT,
                                      comment="Content edited; re-review required.")
    last = question.versions.order_by("-number").first()
    v = _write_version(question, (last.number if last else 0) + 1, p, user, note or "Edited")
    question.current_version = v
    question.save()
    record(user, "question.updated", question, institution=institution, version=v.number)
    return question


# --------------------------------------------------------------------- workflow
TRANSITIONS = {
    (Status.DRAFT, Status.IN_REVIEW): "questions.write",
    (Status.REJECTED, Status.DRAFT): "questions.write",
    (Status.ARCHIVED, Status.DRAFT): "questions.write",
    (Status.DRAFT, Status.APPROVED): "questions.review",
    (Status.IN_REVIEW, Status.APPROVED): "questions.review",
    (Status.DRAFT, Status.REJECTED): "questions.review",
    (Status.IN_REVIEW, Status.REJECTED): "questions.review",
    (Status.APPROVED, Status.PUBLISHED): "questions.review",
    (Status.APPROVED, Status.REJECTED): "questions.review",
    (Status.PUBLISHED, Status.ARCHIVED): "questions.review",
    (Status.APPROVED, Status.ARCHIVED): "questions.review",
    (Status.DRAFT, Status.ARCHIVED): "questions.write",
    (Status.REJECTED, Status.ARCHIVED): "questions.write",
}


def can_transition(user, role, question, to_status):
    cap = TRANSITIONS.get((question.status, to_status))
    if cap is None:
        return False
    if user.is_platform_admin:
        return True
    return role_has(role, cap)


@transaction.atomic
def transition(*, user, role, institution, question, to_status, comment=""):
    """Change review status. Raises PermissionDenied / ValidationError."""
    if question.bank.institution_id != institution.pk and not user.is_platform_admin:
        raise PermissionDenied
    if question.bank.institution_id is not None and question.bank.institution_id != institution.pk:
        raise PermissionDenied
    if not can_transition(user, role, question, to_status):
        if (question.status, to_status) in TRANSITIONS:
            raise PermissionDenied
        raise ValidationError(f"Cannot move a {question.get_status_display().lower()} question to {to_status.lower()}.")
    if to_status in (Status.APPROVED, Status.PUBLISHED, Status.IN_REVIEW):
        v = question.current_version
        data = snapshot_dict(question, v)
        problems = [m for lvl, m in content_problems(data) if lvl == ERROR]
        if problems:
            raise ValidationError(problems)
    if to_status == Status.REJECTED and not comment.strip():
        raise ValidationError("A reason is required when rejecting a question.")
    prior = question.status
    question.status = to_status
    question.save(update_fields=["status", "updated_at"])
    QuestionReview.objects.create(question=question, version=question.current_version, reviewer=user,
                                  from_status=prior, to_status=to_status, comment=comment)
    record(user, f"question.{to_status.lower()}", question, institution=institution, comment=comment)
    return question


# --------------------------------------------------------------------- snapshot
def snapshot_dict(question, version=None):
    """Plain-dict form of a question version, used by validation and as the paper snapshot."""
    v = version or question.current_version
    qt = question.qtype
    opts = list(v.options.all())
    parts = list(v.parts.all())
    return {
        "question_id": str(question.pk), "version_id": str(v.pk), "version_number": v.number, "code": question.code,
        "type_code": qt.code, "type_name": qt.name, "uses_options": qt.uses_options, "allows_parts": qt.allows_parts,
        "marking_style": qt.marking_style,
        "difficulty": question.difficulty, "language": question.language,
        "chapter_id": str(question.chapter_id), "chapter": str(question.chapter), "topic": question.topic.name if question.topic_id else "",
        "marks": str(v.marks),
        "passage": ({"id": str(question.passage_id), "title": question.passage.title, "content": question.passage.content}
                    if question.passage_id else None),
        "content": v.content,
        "options": [{"id": str(o.pk), "content": o.content, "is_correct": o.is_correct} for o in opts],
        "parts": [{"id": str(p.pk), "label": p.label, "content": p.content, "marks": str(p.marks), "answer": p.answer} for p in parts],
        "answer": v.answer, "explanation": v.explanation, "rubric": v.rubric or [],
        "source": question.source.title if question.source_id else "", "is_custom": False,
    }


def build_snapshot(question):
    return snapshot_dict(question)


# --------------------------------------------------------------------- passages
def create_passage(*, user, institution, title, content_doc, chapter):
    if not richtext.plain_text(content_doc):
        raise ValidationError("Passage text is empty.")
    return Passage.objects.create(bank=private_bank(institution), title=title[:200], content=richtext.sanitize_doc(content_doc),
                                  curriculum_subject=chapter.curriculum_subject, chapter=chapter, created_by=user)
