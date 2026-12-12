from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.utils.html import format_html_join

from .models import Chapter, Topic
from .services import enabled_offerings


@login_required
def chapter_options(request):
    off = request.GET.get("curriculum_subject")
    qs = Chapter.objects.filter(curriculum_subject_id=off, curriculum_subject__in=enabled_offerings()) if off else Chapter.objects.none()
    html = format_html_join("", '<option value="{}">{}</option>', [("", "---------")] + [(c.id, str(c)) for c in qs.order_by("number")])
    return HttpResponse(html)


@login_required
def topic_options(request):
    ch = request.GET.get("chapter")
    qs = Topic.objects.filter(chapter_id=ch, chapter__curriculum_subject__in=enabled_offerings()) if ch else Topic.objects.none()
    html = format_html_join("", '<option value="{}">{}</option>', [("", "---------")] + [(t.id, t.name) for t in qs])
    return HttpResponse(html)
