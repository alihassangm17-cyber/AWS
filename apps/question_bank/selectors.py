from django.db.models import Q

from .models import Question

PAGE_SIZE = 25


def filter_questions(institution, params, *, eligible_only=False):
    """Institution-scoped question search used by the bank list and paper replace/add dialogs."""
    qs = (Question.objects.generator_pool(institution) if eligible_only else Question.objects.visible_to(institution))
    qs = qs.select_related("qtype", "chapter", "bank", "topic", "curriculum_subject__grade__curriculum", "curriculum_subject__subject")
    g = params.get
    if g("curriculum_subject"):
        qs = qs.filter(curriculum_subject_id=g("curriculum_subject"))
    if g("chapter"):
        qs = qs.filter(chapter_id=g("chapter"))
    if g("topic"):
        qs = qs.filter(topic_id=g("topic"))
    if g("qtype"):
        qs = qs.filter(qtype__code=g("qtype"))
    if g("difficulty"):
        qs = qs.filter(difficulty=g("difficulty"))
    if g("status") and not eligible_only:
        qs = qs.filter(status=g("status"))
    if g("marks"):
        try:
            qs = qs.filter(marks=g("marks"))
        except Exception:
            pass
    if g("source"):
        qs = qs.filter(Q(source__title__icontains=g("source")) | Q(source_note__icontains=g("source")))
    if g("ownership") == "shared":
        qs = qs.filter(bank__institution__isnull=True)
    elif g("ownership") == "private":
        qs = qs.filter(bank__institution__isnull=False)
    if g("q"):
        qs = qs.filter(Q(code__icontains=g("q")) | Q(search_text__icontains=g("q").lower()))
    return qs.order_by("chapter__number", "qtype__order", "code")
