"""Distribution scoring shared by the solver, the validator and the paper validator."""
from decimal import Decimal


def evaluate_distribution(spec, items):
    """items: iterable of (chapter_id, difficulty, marks) for DISPLAYED questions.

    Returns a list of rule results:
    {kind, key, label, target, actual, tolerance, hard, ok}   (all marks as Decimal)
    """
    items = list(items)
    base = spec.displayed_marks
    out = []
    by_ch, by_df = {}, {}
    for ch, df, m in items:
        by_ch[ch] = by_ch.get(ch, Decimal(0)) + m
        by_df[df] = by_df.get(df, Decimal(0)) + m
    for w in spec.chapter_weights:
        target = base * w.percent / 100
        tol = base * w.tolerance / 100
        actual = by_ch.get(w.chapter_id, Decimal(0))
        out.append({"kind": "chapter", "key": w.chapter_id, "label": spec.chapter_names.get(w.chapter_id, w.chapter_id),
                    "target": target, "actual": actual, "tolerance": tol, "hard": w.hard, "ok": abs(actual - target) <= tol})
    for df, pct in (spec.difficulty or {}).items():
        target = base * Decimal(str(pct)) / 100
        tol = base * spec.difficulty_tolerance / 100
        actual = by_df.get(df, Decimal(0))
        out.append({"kind": "difficulty", "key": df, "label": df.title(), "target": target, "actual": actual,
                    "tolerance": tol, "hard": spec.difficulty_hard, "ok": abs(actual - target) <= tol})
    return out


HARD_PENALTY = 1_000_000.0


def selection_cost(spec, chosen):
    """Lower is better. Hard-rule violations dominate; then marks deviation; then recent reuse."""
    items = [(c.chapter_id, c.difficulty, c.marks) for c in chosen]
    cost = 0.0
    for r in evaluate_distribution(spec, items):
        if r["hard"] and not r["ok"]:
            cost += HARD_PENALTY
        cost += float(abs(r["actual"] - r["target"]))
    if spec.reuse_policy == "PENALIZE":
        cost += 5.0 * sum(1 for c in chosen if c.recently_used)
    return cost
