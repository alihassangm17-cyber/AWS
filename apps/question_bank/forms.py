from decimal import Decimal, InvalidOperation

from django import forms

from apps.academics.models import Chapter, Topic
from apps.academics.services import enabled_offerings

from . import richtext
from .models import Cognitive, Difficulty, Language, Passage, Provenance, QuestionType, RightsStatus, Status

USER_PROVENANCE = [(v, l) for v, l in Provenance.choices if v in ("ORIGINAL", "INSTITUTION_UPLOADED", "LICENSED")]
USER_RIGHTS = RightsStatus.choices


class QuestionMetaForm(forms.Form):
    """Academic and classification metadata. Rich content is parsed separately."""

    curriculum_subject = forms.ModelChoiceField(queryset=None, label="Class / subject")
    chapter = forms.ModelChoiceField(queryset=Chapter.objects.none())
    topic = forms.ModelChoiceField(queryset=Topic.objects.none(), required=False)
    qtype = forms.ModelChoiceField(queryset=QuestionType.objects.filter(is_active=True), label="Question type")
    difficulty = forms.ChoiceField(choices=Difficulty.choices, initial="MEDIUM")
    cognitive_level = forms.ChoiceField(choices=Cognitive.choices, initial="UNDERSTAND")
    marks = forms.DecimalField(min_value=Decimal("0.25"), max_digits=6, decimal_places=2)
    language = forms.ChoiceField(choices=Language.choices, initial="EN")
    code = forms.CharField(max_length=40, required=False, help_text="Leave blank to auto-generate.")
    passage = forms.ModelChoiceField(queryset=Passage.objects.none(), required=False)
    provenance = forms.ChoiceField(choices=USER_PROVENANCE, initial="ORIGINAL")
    rights_status = forms.ChoiceField(choices=USER_RIGHTS, initial="ORIGINAL")
    source_title = forms.CharField(max_length=250, required=False, label="Source")
    source_note = forms.CharField(max_length=250, required=False, label="Page / exercise reference")

    def __init__(self, *args, institution=None, **kwargs):
        super().__init__(*args, **kwargs)
        offerings = enabled_offerings()
        self.fields["curriculum_subject"].queryset = offerings
        self.fields["curriculum_subject"].label_from_instance = lambda o: f"{o.curriculum} · {o.grade.name} · {o.subject.name}"
        sel = self.data.get("curriculum_subject") or self.initial.get("curriculum_subject")
        chapters = Chapter.objects.filter(curriculum_subject__in=offerings)
        if sel:
            chapters = chapters.filter(curriculum_subject_id=sel)
        self.fields["chapter"].queryset = chapters
        ch = self.data.get("chapter") or self.initial.get("chapter")
        topics = Topic.objects.filter(chapter__curriculum_subject__in=offerings)
        self.fields["topic"].queryset = topics.filter(chapter_id=ch) if ch else topics.none() if not self.is_bound else topics
        if institution is not None:
            from .services import private_bank
            self.fields["passage"].queryset = Passage.objects.filter(bank=private_bank(institution))

    def clean(self):
        d = super().clean()
        cs, ch, tp = d.get("curriculum_subject"), d.get("chapter"), d.get("topic")
        if cs and ch and ch.curriculum_subject_id != cs.pk:
            self.add_error("chapter", "Chapter does not belong to the selected class and subject.")
        if ch and tp and tp.chapter_id != ch.pk:
            self.add_error("topic", "Topic does not belong to the selected chapter.")
        ps = d.get("passage")
        if ps and cs and ps.curriculum_subject_id != cs.pk:
            self.add_error("passage", "Passage belongs to a different class/subject.")
        return d


def _dec(value):
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


def parse_rich_post(post):
    """Read rich-editor and structural fields from POST into a service payload (+ parse errors)."""
    errors = []
    payload = {
        "content": richtext.from_html(post.get("content_html", "")),
        "answer": None, "explanation": None, "options": [], "parts": [], "rubric": [],
    }
    ans = richtext.from_html(post.get("answer_html", ""))
    if not richtext.is_empty(ans):
        payload["answer"] = ans
    exp = richtext.from_html(post.get("explanation_html", ""))
    if not richtext.is_empty(exp):
        payload["explanation"] = exp

    opt_html = post.getlist("option_html")
    correct = post.get("option_correct", "")
    for i, h in enumerate(opt_html):
        doc = richtext.from_html(h)
        if richtext.is_empty(doc) and not h.strip():
            continue
        payload["options"].append({"content": doc, "is_correct": str(i) == correct})

    labels, phtml, pmarks, pans = (post.getlist(k) for k in ("part_label", "part_html", "part_marks", "part_answer_html"))
    for i, h in enumerate(phtml):
        if not h.strip() and not (pmarks[i] if i < len(pmarks) else "").strip():
            continue
        m = _dec(pmarks[i]) if i < len(pmarks) else None
        if m is None:
            errors.append(f"Sub-question {i + 1} has invalid marks.")
            m = Decimal(0)
        a = richtext.from_html(pans[i]) if i < len(pans) else None
        payload["parts"].append({"label": labels[i] if i < len(labels) else "", "content": richtext.from_html(h), "marks": m,
                                 "answer": a if a and not richtext.is_empty(a) else None})

    crit, wts = post.getlist("rubric_criterion"), post.getlist("rubric_weight")
    for c, w in zip(crit, wts):
        if c.strip() or w.strip():
            wd = _dec(w)
            payload["rubric"].append({"criterion": c.strip(), "weight": float(wd) if wd is not None else -1})
    return payload, errors
