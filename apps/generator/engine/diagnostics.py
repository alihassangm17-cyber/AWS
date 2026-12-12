"""Explain exactly why a paper cannot be generated."""
from decimal import Decimal

from .candidates import eligible_by_section


def _m(x):
    return format(Decimal(x).normalize(), "f")


def diagnose(spec, candidates):
    """Return a list of human-readable problem dicts: {scope, name, required, available, message}."""
    elig = eligible_by_section(spec, candidates)
    out = []
    for s, pool in zip(spec.sections, elig):
        if len(pool) < s.displayed:
            out.append({
                "scope": "section", "name": s.title, "required": float(s.displayed_marks), "available": float(s.marks * len(pool)),
                "message": (f"Section: {s.title}\nRequired: {s.displayed} question(s) of {_m(s.marks)} mark(s) = {_m(s.displayed_marks)} marks\n"
                            f"Available eligible: {len(pool)} question(s) = {_m(s.marks * len(pool))} marks"
                            f" (types: {', '.join(s.qtypes)}; chapters selected; reuse policy {spec.reuse_policy})")})
    union = {c.id for pool in elig for c in pool}
    need = sum(s.displayed for s in spec.sections)
    if not out and len(union) < need:
        out.append({"scope": "overall", "name": "pool", "required": need, "available": len(union),
                    "message": f"The sections need {need} distinct questions but only {len(union)} eligible questions exist."})
    # passage sharing can reduce usable questions
    seen = {}
    for pool in elig:
        for c in pool:
            if c.passage_id:
                seen.setdefault(c.passage_id, set()).add(c.id)
    base = spec.displayed_marks
    uniq = {c.id: c for pool in elig for c in pool}

    def max_marks(match):
        """Upper bound of displayed marks obtainable from candidates satisfying `match`, given section sizes."""
        total, used = Decimal(0), set()
        for s, pool in zip(spec.sections, elig):
            ok = [c for c in pool if match(c)]
            total += s.marks * min(s.displayed, len(ok))
        return total

    for w in spec.chapter_weights:
        if not w.hard:
            continue
        need_m = base * w.percent / 100 - base * w.tolerance / 100
        have = max_marks(lambda c: c.chapter_id == w.chapter_id)
        if have < need_m:
            name = spec.chapter_names.get(w.chapter_id, w.chapter_id)
            out.append({"scope": "chapter", "name": name, "required": float(need_m), "available": float(have),
                        "message": f"Chapter: {name}\nRequired marks: {_m(need_m)}\nAvailable eligible marks: {_m(have)} (the most the section sizes allow)"})
    if spec.difficulty_hard:
        for df, pct in spec.difficulty.items():
            need_m = base * Decimal(str(pct)) / 100 - base * spec.difficulty_tolerance / 100
            have = max_marks(lambda c: c.difficulty == df)
            if have < need_m:
                out.append({"scope": "difficulty", "name": df, "required": float(need_m), "available": float(have),
                            "message": f"Difficulty: {df.title()}\nRequired marks: {_m(need_m)}\nAvailable eligible marks: {_m(have)} (the most the section sizes allow)"})
    return out


def format_report(problems):
    if not problems:
        return ("Unable to generate the requested paper. The constraints could not be satisfied together, although each "
                "section has enough questions. Relax a hard chapter/difficulty rule or add more approved questions.")
    body = "\n\n".join(p["message"] for p in problems)
    return "Unable to generate the requested paper.\n\n" + body + "\n\nPlease add more approved questions or modify the blueprint."
