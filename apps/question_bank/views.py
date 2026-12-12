import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.academics.services import enabled_offerings
from apps.institutions.models import AssetKind
from apps.institutions.permissions import request_can, require_cap
from apps.institutions.services import store_image_asset

from . import richtext, services
from .forms import QuestionMetaForm, parse_rich_post
from .models import Difficulty, Passage, Question, QuestionType, SourceDocument, Status
from .selectors import PAGE_SIZE, filter_questions


def editor_html(doc):
    return richtext.to_html(doc, lambda a: reverse("institutions:asset", args=[a])) if doc else ""


def type_flags():
    return {t.code: {"uses_options": t.uses_options, "allows_parts": t.allows_parts, "style": t.marking_style,
                     "marks": str(t.default_marks), "id": str(t.pk)} for t in QuestionType.objects.filter(is_active=True)}


def _editor_initial(question):
    """Pre-fill values for the rich editor from a question's current version."""
    v = question.current_version
    opts = [{"html": editor_html(o.content), "correct": o.is_correct} for o in v.options.all()]
    parts = [{"label": p.label, "html": editor_html(p.content), "marks": p.marks, "answer_html": editor_html(p.answer)} for p in v.parts.all()]
    return {"content_html": editor_html(v.content), "answer_html": editor_html(v.answer), "explanation_html": editor_html(v.explanation),
            "options": opts, "parts": parts, "rubric": v.rubric or []}


def rich_from_post(post):
    """Rebuild editor state from a (possibly invalid) POST, always via the sanitiser."""
    payload, _ = parse_rich_post(post)
    return {
        "content_html": editor_html(payload["content"]), "answer_html": editor_html(payload["answer"]),
        "explanation_html": editor_html(payload["explanation"]),
        "options": [{"html": editor_html(o["content"]), "correct": o["is_correct"]} for o in payload["options"]],
        "parts": [{"label": p["label"], "html": editor_html(p["content"]), "marks": p["marks"], "answer_html": editor_html(p["answer"])} for p in payload["parts"]],
        "rubric": payload["rubric"],
    }


def _save_from_post(request, form, question=None):
    cd = form.cleaned_data
    payload, perr = parse_rich_post(request.POST)
    if perr:
        raise ValidationError(perr)
    payload["marks"] = cd["marks"]
    source = None
    if cd["source_title"].strip():
        source, _ = SourceDocument.objects.get_or_create(institution=request.institution, title=cd["source_title"].strip(),
                                                         defaults={"rights_status": cd["rights_status"], "created_by": request.user})
    common = dict(difficulty=cd["difficulty"], cognitive_level=cd["cognitive_level"], language=cd["language"],
                  source_note=cd["source_note"], passage=cd["passage"], source=source, rights_status=cd["rights_status"],
                  chapter=cd["chapter"], topic=cd["topic"])
    if question is None:
        return services.create_question(user=request.user, institution=request.institution, qtype=cd["qtype"], payload=payload,
                                        provenance=cd["provenance"], code=cd["code"], outcome=None, **common)
    meta = dict(common, outcome=None)
    return services.update_question(user=request.user, institution=request.institution, question=question,
                                    qtype=cd["qtype"], payload=payload, meta=meta, note=request.POST.get("change_note", ""))


def _form_ctx(request, form, initial_rich, question=None, errors=None):
    return {"form": form, "rich": initial_rich, "question": question, "type_flags": json.dumps(type_flags()),
            "errors": errors or [], "default_rubric": [], "chapter_url": reverse("academics:chapter_options"),
            "topic_url": reverse("academics:topic_options")}


@require_cap("questions.view")
def question_list(request):
    qs = filter_questions(request.institution, request.GET)
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "question_bank/list.html", {
        "page": page, "qparams": params.urlencode(), "offerings": enabled_offerings(), "qtypes": QuestionType.objects.filter(is_active=True),
        "statuses": Status.choices, "difficulties": Difficulty.choices, "f": request.GET,
        "can_review": request_can(request, "questions.review"), "can_write": request_can(request, "questions.write")})


@require_cap("questions.write")
def question_create(request):
    form = QuestionMetaForm(request.POST or None, institution=request.institution)
    errors = []
    if request.method == "POST" and form.is_valid():
        try:
            q = _save_from_post(request, form)
            messages.success(request, f"Question {q.code} saved as draft.")
            return redirect("question_bank:detail", pk=q.pk)
        except ValidationError as exc:
            errors = exc.messages
    initial_rich = rich_from_post(request.POST)
    return render(request, "question_bank/form.html", _form_ctx(request, form, initial_rich, errors=errors))


def _own_question(request, pk):
    return get_object_or_404(Question.objects.select_related("bank", "qtype", "chapter", "current_version"),
                             pk=pk, bank__institution=request.institution)


@require_cap("questions.write")
def question_edit(request, pk):
    q = _own_question(request, pk)
    q_initial = {"curriculum_subject": q.curriculum_subject_id, "chapter": q.chapter_id, "topic": q.topic_id, "qtype": q.qtype_id,
                 "difficulty": q.difficulty, "cognitive_level": q.cognitive_level, "marks": q.marks, "language": q.language,
                 "code": q.code, "passage": q.passage_id, "provenance": q.provenance if q.provenance in ("ORIGINAL", "INSTITUTION_UPLOADED", "LICENSED") else "ORIGINAL",
                 "rights_status": q.rights_status, "source_title": q.source.title if q.source_id else "", "source_note": q.source_note}
    form = QuestionMetaForm(request.POST or None, initial=q_initial, institution=request.institution)
    errors = []
    if request.method == "POST" and form.is_valid():
        try:
            _save_from_post(request, form, question=q)
            messages.success(request, "New version saved. The question needs review again before it can be used.")
            return redirect("question_bank:detail", pk=q.pk)
        except ValidationError as exc:
            errors = exc.messages
    rich = _editor_initial(q) if request.method != "POST" else rich_from_post(request.POST)
    return render(request, "question_bank/form.html", _form_ctx(request, form, rich, question=q, errors=errors))


@require_cap("questions.view")
def question_detail(request, pk):
    q = get_object_or_404(Question.objects.visible_to(request.institution).select_related(
        "bank", "qtype", "chapter", "topic", "current_version", "passage", "source"), pk=pk)
    v = q.current_version
    allowed = [s for s in Status.values if services.can_transition(request.user, request.role, q, s)] if q.bank.institution_id == request.institution.pk else []
    return render(request, "question_bank/detail.html", {
        "q": q, "v": v, "options": v.options.all(), "parts": v.parts.all(), "versions": q.versions.all(),
        "reviews": q.reviews.select_related("reviewer")[:20], "allowed": allowed,
        "own": q.bank.institution_id == request.institution.pk, "can_write": request_can(request, "questions.write")})


@require_cap("questions.view")
@require_POST
def question_transition(request, pk):
    q = _own_question(request, pk)
    to = request.POST.get("to", "")
    if to not in Status.values:
        raise PermissionDenied
    try:
        services.transition(user=request.user, role=request.role, institution=request.institution, question=q, to_status=to,
                            comment=request.POST.get("comment", ""))
        messages.success(request, f"{q.code} is now {Status(to).label.lower()}.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("question_bank:detail", pk=q.pk)


@require_cap("questions.view")
@require_POST
def bulk_transition(request):
    to = request.POST.get("to", "")
    if to not in Status.values:
        raise PermissionDenied
    ids = request.POST.getlist("ids")
    done = failed = 0
    for q in Question.objects.filter(pk__in=ids, bank__institution=request.institution).select_related("bank", "current_version", "qtype"):
        try:
            services.transition(user=request.user, role=request.role, institution=request.institution, question=q, to_status=to)
            done += 1
        except (ValidationError, PermissionDenied):
            failed += 1
    if done:
        messages.success(request, f"{done} question(s) updated.")
    if failed:
        messages.warning(request, f"{failed} question(s) could not be moved (wrong status, incomplete content or no permission).")
    return redirect(request.POST.get("next") or "question_bank:list")


@require_cap("papers.edit")
@require_POST
def upload_image(request):
    f = request.FILES.get("image")
    if not f:
        return JsonResponse({"error": "No file."}, status=400)
    try:
        a = store_image_asset(institution=request.institution, uploaded_file=f, kind=AssetKind.QUESTION_IMAGE, user=request.user)
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    return JsonResponse({"asset_id": str(a.pk), "url": reverse("institutions:asset", args=[a.pk])})


@require_cap("questions.write")
def passage_list(request):
    from apps.academics.models import Chapter
    errors = []
    if request.method == "POST":
        ch = Chapter.objects.filter(pk=request.POST.get("chapter"), curriculum_subject__in=enabled_offerings()).first()
        doc = richtext.from_html(request.POST.get("content_html", ""))
        title = request.POST.get("title", "").strip()
        if not ch or not title:
            errors.append("Title and chapter are required.")
        else:
            try:
                services.create_passage(user=request.user, institution=request.institution, title=title, content_doc=doc, chapter=ch)
                messages.success(request, "Passage saved. Attach it to a comprehension question from the question form.")
                return redirect("question_bank:passages")
            except ValidationError as exc:
                errors.extend(exc.messages)
    passages = Passage.objects.filter(bank=services.private_bank(request.institution)).select_related("chapter").order_by("-created_at")
    from apps.academics.models import Chapter as C
    return render(request, "question_bank/passages.html", {"passages": passages, "errors": errors,
                                                           "chapters": C.objects.filter(curriculum_subject__in=enabled_offerings()).select_related("curriculum_subject__grade")})
