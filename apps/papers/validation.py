"""Single validation service for generated AND hand-edited papers."""
from decimal import Decimal

from apps.generator.engine.candidates import spec_from_dict
from apps.generator.engine.selection import evaluate_distribution
from apps.question_bank import richtext
from apps.question_bank.validation import content_problems

from . import marking

ERROR, WARNING = "INVALID", "NEEDS_ATTENTION"


def _fmt(d):
    return format(Decimal(d).normalize(), "f")


def validate_paper(doc, chapter_names=None):
    issues = []

    def add(level, scope, msg, ref=None):
        issues.append({"level": level, "scope": scope, "message": msg, "ref": ref})

    sections = doc["sections"]
    if not sections:
        add(ERROR, "paper", "The paper has no sections.")
    seen_sources, seen_text = set(), {}
    for si, s in enumerate(sections):
        label = s["title"] or f"Section {si + 1}"
        n = len(s["questions"])
        if n == 0:
            add(ERROR, "section", f"{label} has no questions.", s.get("id"))
        if int(s["attempt_count"]) < 1 or int(s["attempt_count"]) > max(n, 1):
            add(ERROR, "section", f"{label}: attempt count ({s['attempt_count']}) must be between 1 and the number of questions ({n}).", s.get("id"))
        if int(s["display_count"]) != n:
            add(ERROR, "section", f"{label} has {n} question(s) but the blueprint displays {s['display_count']}.", s.get("id"))
        t = marking.section_totals(s)
        if t["optional"] and not t["uniform"]:
            add(WARNING, "section", f"{label}: optional questions have different marks, so attemptable marks use the lowest-marked questions.", s.get("id"))
        for q in s["questions"]:
            snap = q["snapshot"]
            if q.get("source_question_id"):
                if q["source_question_id"] in seen_sources:
                    add(ERROR, "question", f"The same bank question appears twice ({snap.get('code', '')}).", q["uid"])
                seen_sources.add(q["source_question_id"])
            key = richtext.plain_text(snap.get("content")).strip().lower()
            if key:
                if key in seen_text:
                    add(WARNING, "question", "Another question in this paper has identical text.", q["uid"])
                seen_text[key] = True
            data = dict(snap, marks=q["marks"])
            for lvl, msg in content_problems(data, require_answer=False):
                add(ERROR if lvl == "error" else WARNING, "question", msg, q["uid"])
            if snap.get("marking_style") == "EXPECTED":
                if not (snap.get("answer") and not richtext.is_empty(snap["answer"])) and not (
                        snap.get("parts") and all(p.get("answer") and not richtext.is_empty(p["answer"]) for p in snap["parts"])):
                    add(WARNING, "question", "Expected answer is missing, so the answer key will be incomplete.", q["uid"])

    totals = marking.paper_totals(doc)
    target = Decimal(str(doc["total_marks"]))
    if sections and totals["attemptable_marks"] != target:
        add(ERROR, "paper", f"Attemptable marks ({_fmt(totals['attemptable_marks'])}) do not match the required total ({_fmt(target)}). "
                           "Adjust questions or update the blueprint total.")

    # chapter weightage and difficulty (same rules as the generator)
    bp = doc.get("blueprint") or {}
    dist = []
    if bp.get("sections") is not None and totals["displayed_marks"] > 0:
        spec = spec_from_dict(dict(bp, sections=[]), chapter_names or bp.get("chapter_names"))
        spec.base_override = totals["displayed_marks"]
        items = [(q["snapshot"].get("chapter_id"), q["snapshot"].get("difficulty"), marking.question_marks(q))
                 for s in sections for q in s["questions"]]
        for d in evaluate_distribution(spec, items):
            dist.append({k: (str(v) if isinstance(v, Decimal) else v) for k, v in d.items()})
            if not d["ok"]:
                msg = (f"{d['kind'].title()} {d['label']}: {_fmt(d['actual'])} marks, expected about {_fmt(d['target'])} "
                       f"(±{_fmt(d['tolerance'])}).")
                add(ERROR if d["hard"] else WARNING, "distribution", msg)

    state = "INVALID" if any(i["level"] == ERROR for i in issues) else "NEEDS_ATTENTION" if issues else "VALID"
    return {"state": state, "issues": issues, "distribution": dist,
            "totals": {"displayed_marks": str(totals["displayed_marks"]), "attemptable_marks": str(totals["attemptable_marks"]),
                       "question_count": totals["question_count"]}}
