import json
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.academics.models import Chapter
from apps.audit.services import record
from apps.institutions.permissions import request_can, require_cap
from apps.question_bank.forms import parse_rich_post
from apps.question_bank.models import Difficulty, QuestionType
from apps.question_bank.selectors import filter_questions
from apps.question_bank.views import editor_html, type_flags

from . import editor_services as es
from . import marking, services
from .models import GeneratedPaper, PaperEditEvent, PaperStatus


def _paper(request, pk):
    return get_object_or_404(GeneratedPaper.objects.select_related("institution", "curriculum_subject__grade", "curriculum_subject__subject"),
                             pk=pk, institution=request.institution)


def _editor_context(request, paper, error=None):
    doc = services.serialize(paper)
    totals = marking.paper_totals(doc)
    numbered = {q["uid"]: n for n, _, q in marking.numbered(doc)}
    issues_by_ref = {}
    for i in paper.validation_report.get("issues", []):
        if i.get("ref"):
            issues_by_ref.setdefault(i["ref"], []).append(i)
    sections = []
    for s, t in zip(doc["sections"], totals["sections"]):
        items = []
        for q in s["questions"]:
            snap = q["snapshot"]
            correct = [chr(65 + i) for i, o in enumerate(snap.get("options", [])) if o["is_correct"]]
            items.append({"q": q, "n": numbered[q["uid"]], "marks": marking.question_marks(q), "issues": issues_by_ref.get(q["uid"], []),
                          "correct": ", ".join(correct)})
        sections.append({"s": s, "t": t, "items": items})
    return {"paper": paper, "doc": doc, "totals": totals, "sections": sections, "report": paper.validation_report, "error": error,
            "editable": not paper.is_final and request_can(request, "papers.edit"), "can_undo": services.can_undo(paper),
            "can_redo": services.can_redo(paper), "events": paper.events.order_by("-seq")[:12], "target": Decimal(str(paper.total_marks))}


@require_cap("papers.view")
def paper_list(request):
    qs = GeneratedPaper.objects.filter(institution=request.institution).select_related("curriculum_subject__grade")
    if request.GET.get("status") in PaperStatus.values:
        qs = qs.filter(status=request.GET["status"])
    return render(request, "papers/list.html", {"papers": qs[:200], "f": request.GET})


@require_cap("papers.view")
def editor(request, pk):
    paper = _paper(request, pk)
    return render(request, "papers/editor.html", _editor_context(request, paper))


def _respond(request, paper, error=None):
    paper.refresh_from_db()
    ctx = _editor_context(request, paper, error)
    if request.headers.get("HX-Request"):
        return render(request, "papers/_editor_body.html", ctx)
    if error:
        messages.error(request, error)
    return redirect("papers:editor", pk=paper.pk)


def _qtype(code_or_id):
    return QuestionType.objects.filter(pk=code_or_id).first() if len(str(code_or_id)) == 36 else QuestionType.objects.filter(code=code_or_id).first()


@require_cap("papers.edit")
@require_POST
def action(request, pk):
    paper = _paper(request, pk)
    p, user = request.POST, request.user
    op = p.get("op", "")
    try:
        services.assert_editable(paper)
        if op == "remove":
            es.remove_question(paper, user, p["uid"])
        elif op == "duplicate":
            es.duplicate_question(paper, user, p["uid"])
        elif op == "set_marks":
            es.set_marks(paper, user, p["uid"], p.get("marks", ""))
        elif op == "add_bank":
            es.add_from_bank(paper, user, p["section"], p["question"])
        elif op == "replace":
            es.replace_question(paper, user, p["uid"], p["question"])
        elif op == "edit_question":
            qtype = _qtype(p.get("qtype", ""))
            if not qtype:
                raise ValidationError("Choose a question type.")
            payload, perr = parse_rich_post(p)
            if perr:
                raise ValidationError(perr)
            es.edit_question(paper, user, p["uid"], qtype, payload, p.get("marks", "1"))
        elif op == "add_custom":
            qtype = _qtype(p.get("qtype", ""))
            if not qtype:
                raise ValidationError("Choose a question type.")
            payload, perr = parse_rich_post(p)
            if perr:
                raise ValidationError(perr)
            ch = Chapter.objects.filter(pk=p["chapter"]).first() if p.get("chapter") else None
            if p.get("difficulty", "MEDIUM") not in Difficulty.values:
                raise ValidationError("Invalid difficulty.")
            es.add_custom(paper, user, p["section"], qtype, payload, p.get("marks", "1"), chapter=ch,
                          difficulty=p.get("difficulty", "MEDIUM"), save_to_bank=p.get("save_to_bank") == "on")
        elif op == "edit_section":
            es.edit_section(paper, user, p["section"], title=p.get("title"), instructions=p.get("instructions"),
                            attempt_count=p.get("attempt_count"))
        elif op == "add_section":
            es.add_section(paper, user, p.get("title", ""))
        elif op == "remove_section":
            es.remove_section(paper, user, p["section"])
        elif op == "settings":
            es.update_settings(paper, user, title=p.get("title", paper.title), duration_minutes=p.get("duration_minutes") or paper.duration_minutes,
                               total_marks=p.get("total_marks") or paper.total_marks, instructions=p.get("instructions", paper.instructions),
                               meta={k: p.get(k, "") for k in ("exam_date", "academic_year", "exam_code")})
        elif op == "sync_blueprint":
            es.sync_blueprint(paper, user)
        elif op == "checkpoint":
            services.commit(paper, services.serialize(paper), actor=user, action="save", summary="Saved manually")
        elif op == "refresh":
            pass
        elif op == "undo":
            services.undo(paper, user)
        elif op == "redo":
            services.redo(paper, user)
        else:
            raise ValidationError("Unknown action.")
    except ValidationError as exc:
        return _respond(request, paper, " ".join(exc.messages))
    except KeyError:
        return _respond(request, paper, "Missing form data.")
    return _respond(request, paper)


@require_cap("papers.edit")
@require_POST
def reorder(request, pk):
    paper = _paper(request, pk)
    try:
        layout = json.loads(request.body or "[]")
        es.set_layout(paper, request.user, layout)
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False, "error": "Invalid layout."}, status=400)
    except ValidationError as exc:
        return JsonResponse({"ok": False, "error": " ".join(exc.messages)}, status=400)
    return JsonResponse({"ok": True})


@require_cap("papers.edit")
def question_modal(request, pk, uid=None):
    """Edit modal (uid given) or custom-question modal (section given)."""
    paper = _paper(request, pk)
    services.assert_editable(paper)
    doc = services.serialize(paper)
    ctx = {"paper": paper, "type_flags": json.dumps(type_flags()), "qtypes": QuestionType.objects.filter(is_active=True),
           "difficulties": Difficulty.choices,
           "chapters": Chapter.objects.filter(pk__in=paper.blueprint_snapshot.get("chapters", []) or []).order_by("number")}
    if uid:
        for s in doc["sections"]:
            for q in s["questions"]:
                if q["uid"] == str(uid):
                    snap = q["snapshot"]
                    ctx["q"] = q
                    ctx["selected_type"] = snap.get("type_code")
                    ctx["marks"] = q["marks"]
                    ctx["rich"] = {
                        "content_html": editor_html(snap["content"]), "answer_html": editor_html(snap.get("answer")),
                        "explanation_html": editor_html(snap.get("explanation")),
                        "options": [{"html": editor_html(o["content"]), "correct": o["is_correct"]} for o in snap.get("options", [])],
                        "parts": [{"label": p["label"], "html": editor_html(p["content"]), "marks": p["marks"],
                                   "answer_html": editor_html(p.get("answer"))} for p in snap.get("parts", [])],
                        "rubric": snap.get("rubric", [])}
        if "q" not in ctx:
            raise PermissionDenied
    else:
        ctx["section"] = request.GET.get("section")
        ctx["selected_type"] = "short"
        ctx["marks"] = "1"
        ctx["rich"] = {"content_html": "", "answer_html": "", "explanation_html": "", "options": [], "parts": [], "rubric": []}
    return render(request, "papers/_question_modal.html", ctx)


@require_cap("papers.edit")
def picker_modal(request, pk):
    """Search the question bank to add a question to a section, or to replace an existing one."""
    paper = _paper(request, pk)
    qs = filter_questions(request.institution, request.GET, eligible_only=True)
    qs = qs.filter(curriculum_subject=paper.curriculum_subject)
    in_paper = {q.get("source_question_id") for s in services.serialize(paper)["sections"] for q in s["questions"]}
    results = [q for q in qs[:40] if str(q.pk) not in in_paper]
    ctx = {"paper": paper, "results": results, "section": request.GET.get("section"), "uid": request.GET.get("uid"), "f": request.GET,
           "chapters": Chapter.objects.filter(curriculum_subject=paper.curriculum_subject).order_by("number"),
           "qtypes": QuestionType.objects.filter(is_active=True), "difficulties": Difficulty.choices}
    return render(request, "papers/_picker_modal.html", ctx)


@require_cap("papers.edit")
@require_POST
def finalize_view(request, pk):
    paper = _paper(request, pk)
    try:
        services.finalize(paper, request.user)
        messages.success(request, "Paper finalized. Its content and design are now frozen.")
    except ValidationError as exc:
        messages.error(request, "Cannot finalize: " + " ".join(exc.messages))
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    return redirect("papers:editor", pk=paper.pk)


@require_cap("papers.edit")
@require_POST
def revise(request, pk):
    paper = _paper(request, pk)
    try:
        new = services.create_revision(paper, request.user)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("papers:editor", pk=paper.pk)
    messages.success(request, f"Revision {new.revision_number} created. Edit it, then finalize again.")
    return redirect("papers:editor", pk=new.pk)


@require_cap("papers.edit")
@require_POST
def delete_view(request, pk):
    paper = _paper(request, pk)
    if paper.is_final:
        messages.error(request, "Finalized papers cannot be deleted.")
        return redirect("papers:editor", pk=paper.pk)
    record(request.user, "paper.deleted", paper, institution=request.institution, title=paper.title)
    paper.delete()
    messages.success(request, "Draft deleted.")
    return redirect("papers:list")
