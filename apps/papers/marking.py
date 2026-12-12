"""The ONE authoritative marks calculation.

Generator validation, the editor, the validator and every PDF template read totals from
here. Nothing else may add up marks.
"""
from decimal import Decimal


def D(v):
    return Decimal(str(v))


def question_marks(q):
    """Marks of a paper question: sum of sub-question marks when it has parts, else its own marks."""
    parts = (q.get("snapshot") or {}).get("parts") or []
    if parts:
        return sum((D(p["marks"]) for p in parts), Decimal(0))
    return D(q["marks"])


def section_totals(section):
    marks = sorted(question_marks(q) for q in section["questions"])
    n = len(marks)
    k = max(0, min(int(section["attempt_count"]), n))
    attempt = sum(marks[:k], Decimal(0)) if k < n else sum(marks, Decimal(0))
    return {
        "count": n, "displayed_marks": sum(marks, Decimal(0)), "attemptable_marks": attempt,
        "uniform": len(set(marks)) <= 1, "optional": int(section["attempt_count"]) < n,
    }


def paper_totals(doc):
    secs = [section_totals(s) for s in doc["sections"]]
    return {
        "sections": secs,
        "displayed_marks": sum((s["displayed_marks"] for s in secs), Decimal(0)),
        "attemptable_marks": sum((s["attemptable_marks"] for s in secs), Decimal(0)),
        "question_count": sum(s["count"] for s in secs),
    }


def numbered(doc):
    """Yield (number, section_index, question) for continuous Q-numbering across sections."""
    n = 0
    for si, s in enumerate(doc["sections"]):
        for q in s["questions"]:
            n += 1
            yield n, si, q
