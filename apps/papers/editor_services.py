"""PaperEditingService. Every edit loads the paper document, mutates it, and commits through
`services.commit` (validation + history). The question bank is never modified by these edits
(except the explicit 'save custom question to bank' option, which creates a NEW draft)."""
import copy
import uuid
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError

from apps.academics.models import Chapter
from apps.question_bank import richtext
from apps.question_bank.models import Question, QuestionType
from apps.question_bank.services import build_snapshot, create_question
from apps.question_bank.validation import default_rubric

from . import marking, services


def _doc(paper):
    services.assert_editable(paper)
    return services.serialize(paper)


def _find(doc, uid):
    for si, s in enumerate(doc["sections"]):
        for qi, q in enumerate(s["questions"]):
            if q["uid"] == str(uid):
                return si, qi
    raise ValidationError("Question not found in this paper.")


def _section(doc, section_id):
    for s in doc["sections"]:
        if s["id"] == str(section_id):
            return s
    raise ValidationError("Section not found in this paper.")


def _sync_counts(doc, section):
    """After add/remove/move the displayed count follows the teacher's actual question list.

    Whether a section is optional is decided by the blueprint (attempt < displayed), not by the momentary
    counts, so removing and re-adding a question never turns an optional section into 'attempt all'."""
    n = len(section["questions"])
    idx = next((i for i, s in enumerate(doc["sections"]) if s["id"] == section["id"]), None)
    bp_sections = (doc.get("blueprint") or {}).get("sections") or []
    optional = idx is not None and idx < len(bp_sections) and int(bp_sections[idx]["attempt"]) < int(bp_sections[idx]["displayed"])
    section["display_count"] = n
    section["attempt_count"] = min(int(section["attempt_count"]), n) if optional else n
    if n and section["attempt_count"] < 1:
        section["attempt_count"] = 1


def _entry_from_question(question, marks=None):
    snap = build_snapshot(question)
    return {"uid": str(uuid.uuid4()), "marks": str(marks if marks is not None else question.marks),
            "source_question_id": str(question.pk), "source_version_id": str(question.current_version_id),
            "is_custom": False, "snapshot": snap}


def _eligible_question(paper, question_id):
    q = (Question.objects.generator_pool(paper.institution).filter(pk=question_id)
         .select_related("qtype", "chapter", "topic", "passage", "source", "current_version").first())
    if q is None:
        raise ValidationError("That question is not available (it must be approved or published and visible to your institution).")
    return q


def D(value, field="Marks"):
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationError(f"{field} must be a number.")
    if d <= 0:
        raise ValidationError(f"{field} must be greater than zero.")
    return d


# ------------------------------------------------------------------ question operations
def remove_question(paper, actor, uid):
    doc = _doc(paper)
    si, qi = _find(doc, uid)
    removed = doc["sections"][si]["questions"].pop(qi)
    _sync_counts(doc, doc["sections"][si])
    services.commit(paper, doc, actor=actor, action="remove", summary=f"Removed {removed['snapshot'].get('code', 'question')}")


def add_from_bank(paper, actor, section_id, question_id):
    doc = _doc(paper)
    q = _eligible_question(paper, question_id)
    if any(x.get("source_question_id") == str(q.pk) for s in doc["sections"] for x in s["questions"]):
        raise ValidationError("That question is already in this paper.")
    sec = _section(doc, section_id)
    sec["questions"].append(_entry_from_question(q))
    _sync_counts(doc, sec)
    services.commit(paper, doc, actor=actor, action="add", summary=f"Added {q.code} to {sec['title']}")


def replace_question(paper, actor, uid, question_id):
    doc = _doc(paper)
    si, qi = _find(doc, uid)
    q = _eligible_question(paper, question_id)
    if any(x.get("source_question_id") == str(q.pk) for s in doc["sections"] for x in s["questions"]):
        raise ValidationError("That question is already in this paper.")
    old = doc["sections"][si]["questions"][qi]
    doc["sections"][si]["questions"][qi] = _entry_from_question(q)
    services.commit(paper, doc, actor=actor, action="replace",
                    summary=f"Replaced {old['snapshot'].get('code', 'question')} with {q.code}")


def duplicate_question(paper, actor, uid):
    doc = _doc(paper)
    si, qi = _find(doc, uid)
    clone = copy.deepcopy(doc["sections"][si]["questions"][qi])
    clone.update(uid=str(uuid.uuid4()), source_question_id=None, source_version_id=None, is_custom=True)
    clone["snapshot"]["code"] = (clone["snapshot"].get("code", "Q") + "-copy")[:40]
    clone["snapshot"]["question_id"] = None
    for o in clone["snapshot"].get("options", []):
        o["id"] = str(uuid.uuid4())
    doc["sections"][si]["questions"].insert(qi + 1, clone)
    _sync_counts(doc, doc["sections"][si])
    services.commit(paper, doc, actor=actor, action="duplicate", summary="Duplicated a question")


def set_layout(paper, actor, layout):
    """layout: [{"section": id, "questions": [uid, ...]}, ...] (drag-and-drop result)."""
    doc = _doc(paper)
    index = {q["uid"]: q for s in doc["sections"] for q in s["questions"]}
    flat = [u for item in layout for u in item.get("questions", [])]
    if sorted(flat) != sorted(index) or len(flat) != len(set(flat)):
        raise ValidationError("The new order does not match the paper's questions.")
    by_id = {s["id"]: s for s in doc["sections"]}
    if {i["section"] for i in layout} - set(by_id):
        raise ValidationError("Unknown section in layout.")
    for item in layout:
        sec = by_id[item["section"]]
        sec["questions"] = [index[u] for u in item["questions"]]
        _sync_counts(doc, sec)
    services.commit(paper, doc, actor=actor, action="reorder", summary="Reordered questions")


def set_marks(paper, actor, uid, marks):
    doc = _doc(paper)
    si, qi = _find(doc, uid)
    q = doc["sections"][si]["questions"][qi]
    if q["snapshot"].get("parts"):
        raise ValidationError("This question has sub-questions. Change the marks of its sub-questions instead.")
    q["marks"] = str(D(marks))
    services.commit(paper, doc, actor=actor, action="marks", summary=f"Changed marks to {q['marks']}")


# ------------------------------------------------------------------ content edits
def snapshot_from_payload(qtype, payload, marks, base=None, chapter=None, difficulty=None):
    """Build/replace the editable snapshot fields from a parsed editor payload."""
    snap = copy.deepcopy(base) if base else {
        "question_id": None, "version_id": None, "version_number": None, "code": "CUSTOM", "difficulty": difficulty or "MEDIUM",
        "language": "EN", "chapter_id": str(chapter.pk) if chapter else None, "chapter": str(chapter) if chapter else "", "topic": "",
        "passage": None, "source": "Custom question", "is_custom": True}
    snap.update(type_code=qtype.code, type_name=qtype.name, uses_options=qtype.uses_options, allows_parts=qtype.allows_parts,
                marking_style=qtype.marking_style)
    if difficulty:
        snap["difficulty"] = difficulty
    snap["content"] = richtext.sanitize_doc(payload["content"])
    snap["answer"] = richtext.sanitize_doc(payload["answer"]) if payload.get("answer") else None
    snap["explanation"] = richtext.sanitize_doc(payload["explanation"]) if payload.get("explanation") else None
    snap["options"] = [{"id": str(uuid.uuid4()), "content": richtext.sanitize_doc(o["content"]), "is_correct": bool(o["is_correct"])}
                       for o in payload.get("options", [])] if qtype.uses_options else []
    snap["parts"] = [{"id": str(uuid.uuid4()), "label": p.get("label") or chr(97 + i), "content": richtext.sanitize_doc(p["content"]),
                      "marks": str(p["marks"]), "answer": richtext.sanitize_doc(p["answer"]) if p.get("answer") else None}
                     for i, p in enumerate(payload.get("parts", []))] if qtype.allows_parts else []
    rubric = payload.get("rubric") or []
    snap["rubric"] = rubric if rubric else (default_rubric(qtype.code) if qtype.marking_style == "RUBRIC" else [])
    snap["marks"] = str(marks)
    return snap


def edit_question(paper, actor, uid, qtype, payload, marks):
    doc = _doc(paper)
    si, qi = _find(doc, uid)
    q = doc["sections"][si]["questions"][qi]
    parts_total = sum((Decimal(str(p["marks"])) for p in payload.get("parts", [])), Decimal(0))
    marks = parts_total if payload.get("parts") else D(marks)
    q["snapshot"] = snapshot_from_payload(qtype, payload, marks, base=q["snapshot"])
    q["marks"] = str(marks)
    services.commit(paper, doc, actor=actor, action="edit", summary=f"Edited {q['snapshot'].get('code', 'question')}")


def add_custom(paper, actor, section_id, qtype, payload, marks, chapter=None, difficulty="MEDIUM", save_to_bank=False):
    doc = _doc(paper)
    sec = _section(doc, section_id)
    parts_total = sum((Decimal(str(p["marks"])) for p in payload.get("parts", [])), Decimal(0))
    marks = parts_total if payload.get("parts") else D(marks)
    if chapter is not None and chapter.curriculum_subject_id != paper.curriculum_subject_id:
        raise ValidationError("Chapter does not belong to this paper's class and subject.")
    snap = snapshot_from_payload(qtype, payload, marks, chapter=chapter, difficulty=difficulty)
    entry = {"uid": str(uuid.uuid4()), "marks": str(marks), "source_question_id": None, "source_version_id": None,
             "is_custom": True, "snapshot": snap}
    note = None
    if save_to_bank:
        if chapter is None:
            raise ValidationError("Choose a chapter to save this question to the question bank.")
        bank_payload = dict(payload, marks=marks)
        q = create_question(user=actor, institution=paper.institution, qtype=qtype, payload=bank_payload, chapter=chapter,
                            difficulty=difficulty)
        entry["snapshot"].update(code=q.code, question_id=str(q.pk))
        note = q.code
    sec["questions"].append(entry)
    _sync_counts(doc, sec)
    services.commit(paper, doc, actor=actor, action="add_custom", summary="Added a custom question" + (f" (saved to bank as {note})" if note else ""))


# ------------------------------------------------------------------ sections and settings
def edit_section(paper, actor, section_id, *, title=None, instructions=None, attempt_count=None):
    doc = _doc(paper)
    s = _section(doc, section_id)
    if title is not None:
        if not title.strip():
            raise ValidationError("Section title cannot be empty.")
        s["title"] = title.strip()[:120]
    if instructions is not None:
        s["instructions"] = instructions.strip()[:400]
    if attempt_count is not None:
        try:
            n = int(attempt_count)
        except (TypeError, ValueError):
            raise ValidationError("Attempt count must be a whole number.")
        if n < 1 or n > len(s["questions"]):
            raise ValidationError(f"Attempt count must be between 1 and {len(s['questions'])}.")
        s["attempt_count"] = n
    services.commit(paper, doc, actor=actor, action="section", summary=f"Edited section {s['title']}")


def add_section(paper, actor, title):
    doc = _doc(paper)
    doc["sections"].append({"id": str(uuid.uuid4()), "title": (title or "New section").strip()[:120], "instructions": "",
                            "display_count": 0, "attempt_count": 1, "marks_per_question": None, "questions": []})
    services.commit(paper, doc, actor=actor, action="add_section", summary="Added a section")


def remove_section(paper, actor, section_id):
    doc = _doc(paper)
    s = _section(doc, section_id)
    if s["questions"]:
        raise ValidationError("Move or delete the section's questions first.")
    doc["sections"] = [x for x in doc["sections"] if x["id"] != s["id"]]
    services.commit(paper, doc, actor=actor, action="remove_section", summary=f"Removed section {s['title']}")


def update_settings(paper, actor, *, title, duration_minutes, total_marks, instructions, meta):
    doc = _doc(paper)
    if not title.strip():
        raise ValidationError("Title is required.")
    doc.update(title=title.strip(), instructions=instructions.strip(), duration_minutes=int(duration_minutes),
               total_marks=str(D(total_marks, "Total marks")))
    doc["meta"] = {**doc.get("meta", {}), **{k: str(v)[:100] for k, v in meta.items()}}
    services.commit(paper, doc, actor=actor, action="settings", summary="Updated paper settings")


def sync_blueprint(paper, actor):
    """Deliberate blueprint change: adopt the paper's actual section counts and attemptable total."""
    doc = _doc(paper)
    totals = marking.paper_totals(doc)
    bp = doc.setdefault("blueprint", {})
    old = bp.get("sections", [])
    bp["sections"] = [dict(old[i] if i < len(old) else {"qtypes": [], "instructions": ""}, title=s["title"], displayed=len(s["questions"]),
                           attempt=int(s["attempt_count"]),
                           marks_per_question=str(s["marks_per_question"] or (s["questions"][0]["marks"] if s["questions"] else "1")))
                      for i, s in enumerate(doc["sections"])]
    doc["total_marks"] = str(totals["attemptable_marks"])
    bp["total_marks"] = str(totals["attemptable_marks"])
    services.commit(paper, doc, actor=actor, action="sync_blueprint",
                    summary=f"Blueprint updated to match the paper ({totals['attemptable_marks']} marks)")
