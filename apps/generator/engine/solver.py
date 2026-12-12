"""Constraint solving. CP-SAT (OR-Tools) when available; deterministic local search otherwise."""
import random
import time
from dataclasses import dataclass, field

from .candidates import eligible_by_section
from .selection import HARD_PENALTY, selection_cost, evaluate_distribution


@dataclass
class SolveResult:
    status: str                     # OPTIMAL | FEASIBLE | INFEASIBLE | NOT_FOUND
    selection: list = field(default_factory=list)   # list (per section) of lists of Candidate
    backend: str = ""
    cost: float = 0.0


def ortools_available():
    try:
        from ortools.sat.python import cp_model  # noqa: F401
        return True
    except Exception:
        return False


def solve(spec, candidates, *, seed, time_limit=10.0, backend="auto"):
    elig = eligible_by_section(spec, candidates)
    if any(len(p) < s.displayed for s, p in zip(spec.sections, elig)):
        return SolveResult("INFEASIBLE", backend="precheck")
    use_cp = backend == "cpsat" or (backend == "auto" and ortools_available())
    if backend == "cpsat" and not ortools_available():
        raise RuntimeError("GENERATOR_SOLVER=cpsat but ortools is not installed.")
    return _solve_cpsat(spec, elig, seed, time_limit) if use_cp else _solve_local(spec, elig, seed, time_limit)


# ------------------------------------------------------------------ CP-SAT
def _solve_cpsat(spec, elig, seed, time_limit):
    from ortools.sat.python import cp_model

    rng = random.Random(seed)
    m = cp_model.CpModel()
    x = {}
    by_id = {}
    for si, pool in enumerate(elig):
        for c in pool:
            x[si, c.id] = m.NewBoolVar(f"x_{si}_{len(x)}")
            by_id[c.id] = c
    for si, s in enumerate(spec.sections):
        m.Add(sum(x[si, c.id] for c in elig[si]) == s.displayed)
    for cid in by_id:
        vars_ = [x[si, cid] for si in range(len(elig)) if (si, cid) in x]
        if len(vars_) > 1:
            m.Add(sum(vars_) <= 1)
    passages = {}
    for (si, cid), v in x.items():
        p = by_id[cid].passage_id
        if p:
            passages.setdefault(p, []).append(v)
    for vs in passages.values():
        if len(vs) > 1:
            m.Add(sum(vs) <= 1)
    dups = {}
    for (si, cid), v in x.items():
        k = by_id[cid].dup_key
        if k:
            dups.setdefault(k, []).append(v)
    for vs in dups.values():
        if len(vs) > 1:
            m.Add(sum(vs) <= 1)

    S = 100  # marks scaled to integers (supports quarter marks)
    base = int(spec.displayed_marks * S)
    marks = {cid: int(c.marks * S) for cid, c in by_id.items()}
    obj = []

    def rule(expr, target, tol, hard):
        if hard:
            m.Add(expr >= target - tol)
            m.Add(expr <= target + tol)
        dev = m.NewIntVar(0, max(base, 1) * 2, "dev")
        m.Add(dev >= expr - target)
        m.Add(dev >= target - expr)
        obj.append(10 * dev)

    for w in spec.chapter_weights:
        expr = sum(marks[cid] * v for (si, cid), v in x.items() if by_id[cid].chapter_id == w.chapter_id)
        rule(expr, int(base * w.percent / 100), int(base * w.tolerance / 100), w.hard)
    for df, pct in (spec.difficulty or {}).items():
        expr = sum(marks[cid] * v for (si, cid), v in x.items() if by_id[cid].difficulty == df)
        rule(expr, int(base * pct / 100), int(base * spec.difficulty_tolerance / 100), spec.difficulty_hard)
    for (si, cid), v in x.items():
        c = by_id[cid]
        if spec.reuse_policy == "PENALIZE" and c.recently_used:
            obj.append(500 * v)
        obj.append(rng.randint(0, 40) * v)  # seeded noise -> varied but reproducible papers
    m.Minimize(sum(obj))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit)
    solver.parameters.random_seed = int(seed) % (2**31 - 1)
    try:
        solver.parameters.num_workers = 1  # deterministic for a given seed
    except Exception:
        pass
    status = solver.Solve(m)
    names = {cp_model.OPTIMAL: "OPTIMAL", cp_model.FEASIBLE: "FEASIBLE", cp_model.INFEASIBLE: "INFEASIBLE"}
    st = names.get(status, "NOT_FOUND")
    if st in ("INFEASIBLE", "NOT_FOUND"):
        return SolveResult(st, backend="cpsat")
    sel = [[by_id[cid] for (si2, cid), v in x.items() if si2 == si and solver.Value(v)] for si in range(len(elig))]
    return SolveResult(st, sel, "cpsat", selection_cost(spec, [c for s in sel for c in s]))


# ------------------------------------------------------------------ local search
def _flat(sel):
    return [c for s in sel for c in s]


def _greedy(spec, elig, rng):
    order = sorted(range(len(spec.sections)), key=lambda i: len(elig[i]) - spec.sections[i].displayed)
    chosen = [[] for _ in spec.sections]
    used, passages, dups = set(), set(), set()
    for si in order:
        for _ in range(spec.sections[si].displayed):
            pool = [c for c in elig[si] if c.id not in used and not (c.passage_id and c.passage_id in passages)
                    and not (c.dup_key and c.dup_key in dups)]
            if not pool:
                return None
            cur = _flat(chosen)
            scored = [(selection_cost(spec, cur + [c]), rng.random(), c) for c in pool]
            _, _, best = min(scored, key=lambda t: (t[0], t[1]))
            chosen[si].append(best)
            used.add(best.id)
            if best.passage_id:
                passages.add(best.passage_id)
            if best.dup_key:
                dups.add(best.dup_key)
    return chosen


def _improve(spec, elig, chosen, rng, deadline, max_iter=3000):
    cost = selection_cost(spec, _flat(chosen))
    for _ in range(max_iter):
        if cost == 0 or time.monotonic() > deadline:
            break
        si = rng.randrange(len(chosen))
        if not chosen[si]:
            continue
        i = rng.randrange(len(chosen[si]))
        old = chosen[si][i]
        used = {c.id for c in _flat(chosen)}
        passages = {c.passage_id for c in _flat(chosen) if c.passage_id and c.id != old.id}
        dups = {c.dup_key for c in _flat(chosen) if c.dup_key and c.id != old.id}
        pool = [c for c in elig[si] if c.id not in used and not (c.passage_id and c.passage_id in passages)
                and not (c.dup_key and c.dup_key in dups)]
        if not pool:
            continue
        new = rng.choice(pool)
        chosen[si][i] = new
        new_cost = selection_cost(spec, _flat(chosen))
        if new_cost <= cost:
            cost = new_cost
        else:
            chosen[si][i] = old
    return chosen


def _solve_local(spec, elig, seed, time_limit):
    rng = random.Random(seed)
    deadline = time.monotonic() + float(time_limit)
    best, best_cost = None, None
    for attempt in range(30):
        sel = _greedy(spec, elig, rng)
        if sel is None:
            continue
        sel = _improve(spec, elig, sel, rng, deadline)
        cost = selection_cost(spec, _flat(sel))
        if best is None or cost < best_cost:
            best, best_cost = [list(s) for s in sel], cost
        if best_cost == 0 or time.monotonic() > deadline:
            break
    if best is None or best_cost >= HARD_PENALTY:
        return SolveResult("NOT_FOUND", backend="local", cost=best_cost or 0.0)
    return SolveResult("FEASIBLE", best, "local", best_cost)
