from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.academics.services import enabled_offerings
from apps.institutions.permissions import require_cap
from apps.question_bank.models import RightsStatus

from . import ai, services, validators
from .models import BatchStatus, QuestionImportBatch


def _batch(request, pk):
    return get_object_or_404(QuestionImportBatch, pk=pk, institution=request.institution)


@require_cap("imports.run")
def import_list(request):
    if request.method == "POST":
        f = request.FILES.get("file")
        if not f:
            messages.error(request, "Choose a file to upload.")
        else:
            defaults = {"curriculum_subject": request.POST.get("curriculum_subject") or "",
                        "rights_status": request.POST.get("rights_status") or "UNKNOWN"}
            if defaults["curriculum_subject"] and not enabled_offerings().filter(pk=defaults["curriculum_subject"]).exists():
                defaults["curriculum_subject"] = ""
            try:
                batch = services.ingest_upload(institution=request.institution, user=request.user, uploaded_file=f, defaults=defaults,
                                               use_ai=request.POST.get("use_ai") == "on")
                return redirect("imports:detail", pk=batch.pk)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
    return render(request, "imports/list.html", {
        "batches": QuestionImportBatch.objects.filter(institution=request.institution)[:30], "offerings": enabled_offerings(),
        "rights": RightsStatus.choices, "ai_enabled": ai.get_provider() is not None})


@require_cap("imports.run")
def import_detail(request, pk):
    batch = _batch(request, pk)
    issues = {}
    for i in batch.issues.all():
        issues.setdefault(i.row_number, []).append(i)
    rows = []
    for r in batch.rows[:300]:
        rows.append({"r": r, "n": r["_row_number"], "v": r.get("_v"), "include": bool(r.get("_include")), "issues": issues.get(r["_row_number"], []),
                     "fields": {c: validators.get(r, batch.mapping, c) for c in
                                ("chapter", "topic", "question_type", "difficulty", "marks", "question_content", "answer", "correct_option")}})
    return render(request, "imports/detail.html", {
        "batch": batch, "rows": rows, "canon": validators.CANONICAL[:14], "mapping": batch.mapping, "headers": batch.headers,
        "counts": {s: sum(1 for r in batch.rows if r.get("_v", {}).get("status") == s) for s in ("ok", "warning", "error")},
        "total": len(batch.rows), "editable": batch.status in (BatchStatus.UPLOADED, BatchStatus.VALIDATED)})


@require_cap("imports.run")
@require_POST
def import_mapping(request, pk):
    batch = _batch(request, pk)
    mapping = {c: request.POST.get(f"map_{c}") for c in validators.CANONICAL if request.POST.get(f"map_{c}")}
    services.set_mapping(batch, mapping)
    try:
        services.validate_batch(batch)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("imports:detail", pk=batch.pk)


@require_cap("imports.run")
@require_POST
def import_validate(request, pk):
    batch = _batch(request, pk)
    try:
        services.validate_batch(batch)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("imports:detail", pk=batch.pk)


@require_cap("imports.run")
@require_POST
def import_row(request, pk, row_number):
    batch = _batch(request, pk)
    values = {c: request.POST[c] for c in validators.CANONICAL if c in request.POST}
    try:
        services.correct_row(batch, row_number, values)
        services.validate_batch(batch)
        messages.success(request, f"Row {row_number} updated and re-validated.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("imports:detail", pk=batch.pk)


@require_cap("imports.run")
@require_POST
def import_commit(request, pk):
    batch = _batch(request, pk)
    try:
        if request.POST.get("selection_submitted"):
            services.set_inclusion(batch, {int(x) for x in request.POST.getlist("include")})
        created, failed = services.commit_batch(batch, request.user)
        messages.success(request, f"{created} question(s) imported as drafts. Review and publish them from the question bank.")
        if failed:
            messages.warning(request, f"{len(failed)} row(s) could not be imported; see the issue list.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("imports:detail", pk=batch.pk)


@require_cap("imports.run")
def import_template(request, fmt):
    if fmt == "csv":
        resp = HttpResponse(services.template_csv(), content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="question_import_template.csv"'
    else:
        resp = HttpResponse(services.template_xlsx(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = 'attachment; filename="question_import_template.xlsx"'
    return resp
