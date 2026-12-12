"""Pure structural validation of a question's content.

Shared by the question bank, importer and paper validator so that there is one
definition of "a complete question".
"""
from decimal import Decimal, InvalidOperation

from . import richtext

ERROR, WARNING = "error", "warning"

DEFAULT_RUBRICS = {
    "essay": [("Content and relevance", 40), ("Organization", 20), ("Grammar", 20), ("Vocabulary", 10), ("Spelling and punctuation", 10)],
    "paragraph": [("Content and relevance", 40), ("Organization", 20), ("Grammar", 20), ("Vocabulary", 10), ("Spelling and punctuation", 10)],
    "summary": [("Content and relevance", 40), ("Organization", 20), ("Grammar", 20), ("Vocabulary", 10), ("Spelling and punctuation", 10)],
    "letter": [("Format", 25), ("Relevance and content", 30), ("Language", 30), ("Presentation", 15)],
    "application": [("Format", 25), ("Relevance and content", 30), ("Language", 30), ("Presentation", 15)],
}
GENERIC_RUBRIC = [("Content and relevance", 50), ("Language accuracy", 30), ("Organization and presentation", 20)]


def default_rubric(type_code):
    rows = DEFAULT_RUBRICS.get(type_code, GENERIC_RUBRIC)
    return [{"criterion": c, "weight": w} for c, w in rows]


def dec(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def rubric_problems(rubric):
    if not rubric:
        return ["Rubric is empty."]
    total = Decimal(0)
    for row in rubric:
        w = dec(row.get("weight")) if isinstance(row, dict) else None
        if w is None or w < 0 or not str(row.get("criterion", "")).strip():
            return ["Each rubric row needs a criterion and a non-negative weight."]
        total += w
    if abs(total - 100) > Decimal("0.01"):
        return [f"Rubric weights must total 100% (currently {total.normalize()}%)."]
    return []


def content_problems(data, *, require_answer=True):
    """data keys: content, marks, uses_options, allows_parts, marking_style, options, parts,
    answer, rubric, type_code. Returns a list of (level, message)."""
    out = []
    if richtext.is_empty(data.get("content")):
        out.append((ERROR, "Question text is empty."))
    marks = dec(data.get("marks"))
    if marks is None or marks <= 0:
        out.append((ERROR, "Marks must be greater than zero."))
    options = data.get("options") or []
    parts = data.get("parts") or []

    if data.get("uses_options"):
        if len(options) < 2:
            out.append((ERROR, "Provide at least two options."))
        if any(richtext.is_empty(o.get("content")) for o in options):
            out.append((ERROR, "An option is empty."))
        correct = sum(1 for o in options if o.get("is_correct"))
        if correct != 1:
            out.append((ERROR, f"Exactly one correct option is required (found {correct})."))
        if data.get("type_code") == "true_false" and len(options) != 2:
            out.append((ERROR, "True/False needs exactly two options."))
    elif options:
        out.append((ERROR, "This question type does not use options."))

    if parts:
        if not data.get("allows_parts"):
            out.append((ERROR, "This question type does not allow sub-questions."))
        psum = Decimal(0)
        for i, p in enumerate(parts, 1):
            pm = dec(p.get("marks"))
            if pm is None or pm <= 0:
                out.append((ERROR, f"Sub-question {i} needs marks greater than zero."))
            else:
                psum += pm
            if richtext.is_empty(p.get("content")):
                out.append((ERROR, f"Sub-question {i} is empty."))
        if marks is not None and psum != marks:
            out.append((ERROR, f"Sub-question marks ({psum.normalize()}) must equal the question marks ({marks.normalize()})."))

    style = data.get("marking_style")
    if style == "EXPECTED":
        has_answer = (data.get("answer") and not richtext.is_empty(data["answer"])) or (
            parts and all(p.get("answer") and not richtext.is_empty(p["answer"]) for p in parts)
        )
        if not has_answer:
            out.append((ERROR if require_answer else WARNING, "Expected answer is missing."))
    elif style == "RUBRIC":
        for msg in rubric_problems(data.get("rubric") or default_rubric(data.get("type_code", ""))):
            out.append((ERROR, msg))
    return out
