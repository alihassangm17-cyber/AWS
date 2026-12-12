"""Independent verification of a selection against a spec. Never trusts the solver."""
from decimal import Decimal

from .candidates import is_eligible
from .selection import evaluate_distribution

VALID, ATTENTION, INVALID = "VALID", "NEEDS_ATTENTION", "INVALID"


def _check(report, name, ok, detail="", level="hard"):
    report["checks"].append({"name": name, "ok": ok, "detail": detail, "level": level})


def validate_selection(spec, selection):
    """selection: list (per section) of lists of Candidate."""
    r = {"checks": []}
    ids = [c.id for sec in selection for c in sec]
    _check(r, "No duplicate questions", len(ids) == len(set(ids)), "A question was selected twice." if len(ids) != len(set(ids)) else "")
    passages = [c.passage_id for sec in selection for c in sec if c.passage_id]
    _check(r, "No repeated passages", len(passages) == len(set(passages)))
    keys = [c.dup_key for sec in selection for c in sec if c.dup_key]
    _check(r, "No questions with identical text", len(keys) == len(set(keys)), "Two selected questions have the same text." if len(keys) != len(set(keys)) else "")
    for s, sec in zip(spec.sections, selection):
        _check(r, f"{s.title}: {s.displayed} question(s)", len(sec) == s.displayed, f"found {len(sec)}")
        bad = [c.code for c in sec if not is_eligible(spec, s, c)]
        _check(r, f"{s.title}: type and marks match", not bad, ", ".join(bad))
        _check(r, f"{s.title}: attempt ≤ displayed", s.attempt <= s.displayed)
    _check(r, "Attemptable marks equal total marks", spec.attemptable_marks == spec.total_marks,
           f"{spec.attemptable_marks} vs {spec.total_marks}")
    items = [(c.chapter_id, c.difficulty, c.marks) for sec in selection for c in sec]
    for d in evaluate_distribution(spec, items):
        _check(r, f"{d['kind'].title()} {d['label']}: target {d['target'].normalize():f}, actual {d['actual'].normalize():f}",
               d["ok"], f"allowed ±{d['tolerance'].normalize():f}", "hard" if d["hard"] else "soft")
    if any(not c["ok"] and c["level"] == "hard" for c in r["checks"]):
        r["status"] = INVALID
    elif any(not c["ok"] for c in r["checks"]):
        r["status"] = ATTENTION
    else:
        r["status"] = VALID
    return r
