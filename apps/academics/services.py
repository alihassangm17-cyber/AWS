from .models import Chapter, CurriculumSubject, Topic


def enabled_offerings():
    """Curriculum-subject offerings usable in the UI (subject enabled; V1 = English)."""
    return (
        CurriculumSubject.objects.filter(is_enabled=True, subject__is_enabled=True,
                                         grade__curriculum__is_active=True, grade__curriculum__board__is_active=True)
        .select_related("grade__curriculum__board", "subject")
        .order_by("grade__curriculum__board__name", "grade__curriculum__name", "grade__level")
    )


def chapters_for(offering):
    return Chapter.objects.filter(curriculum_subject=offering).order_by("number")


def topics_for(chapter_ids):
    return Topic.objects.filter(chapter_id__in=chapter_ids).select_related("chapter").order_by("chapter__number", "order", "name")
