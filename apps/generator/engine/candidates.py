"""Plain data structures for the generation engine (no Django imports)."""
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class Candidate:
    id: str
    code: str
    qtype: str
    marks: Decimal
    difficulty: str
    chapter_id: str
    topic_id: str | None = None
    passage_id: str | None = None
    recently_used: bool = False
    dup_key: str = ""          # identical question text => same key; at most one per paper


@dataclass(frozen=True)
class SectionSpec:
    index: int
    title: str
    qtypes: tuple
    marks: Decimal          # marks per question
    displayed: int
    attempt: int

    @property
    def displayed_marks(self):
        return self.marks * self.displayed

    @property
    def attemptable_marks(self):
        return self.marks * self.attempt


@dataclass(frozen=True)
class ChapterWeight:
    chapter_id: str
    percent: Decimal
    hard: bool = False
    tolerance: int = 10


@dataclass
class Spec:
    sections: list
    total_marks: Decimal
    chapter_ids: frozenset
    difficulty: dict = field(default_factory=dict)       # {"EASY": Decimal(30), ...}
    difficulty_hard: bool = False
    difficulty_tolerance: int = 15
    chapter_weights: list = field(default_factory=list)
    reuse_policy: str = "PENALIZE"                       # ALLOW | PENALIZE | EXCLUDE
    chapter_names: dict = field(default_factory=dict)
    base_override: Decimal | None = None   # paper validation measures against actual displayed marks

    @property
    def displayed_marks(self):
        if self.base_override is not None:
            return self.base_override
        return sum((s.displayed_marks for s in self.sections), Decimal(0))

    @property
    def attemptable_marks(self):
        return sum((s.attemptable_marks for s in self.sections), Decimal(0))


def is_eligible(spec, section, c):
    if c.qtype not in section.qtypes or c.marks != section.marks or c.chapter_id not in spec.chapter_ids:
        return False
    if spec.reuse_policy == "EXCLUDE" and c.recently_used:
        return False
    return True


def eligible_by_section(spec, candidates):
    return [[c for c in candidates if is_eligible(spec, s, c)] for s in spec.sections]


def spec_from_dict(bp, chapter_names=None):
    """Build a Spec from a blueprint dict (see blueprints.services.blueprint_to_dict)."""
    def D(v):
        return Decimal(str(v))
    sections = [SectionSpec(i, s["title"], tuple(s["qtypes"]), D(s["marks_per_question"]), int(s["displayed"]), int(s["attempt"]))
                for i, s in enumerate(bp.get("sections", []))]
    return Spec(
        sections=sections, total_marks=D(bp["total_marks"]), chapter_ids=frozenset(bp.get("chapters", [])),
        difficulty={k: D(v) for k, v in (bp.get("difficulty") or {}).items()},
        difficulty_hard=bool(bp.get("difficulty_hard")), difficulty_tolerance=int(bp.get("difficulty_tolerance") or 15),
        chapter_weights=[ChapterWeight(w["chapter"], D(w["percent"]), bool(w.get("hard")), int(w.get("tolerance") or 10))
                         for w in bp.get("chapter_weights", [])],
        reuse_policy=bp.get("reuse_policy", "PENALIZE"), chapter_names=chapter_names or {})
