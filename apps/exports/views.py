from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.institutions.permissions import require_cap
from apps.papers.models import GeneratedPaper

from . import services
from .models import ExportKind, PaperExport
from .rendering import KINDS, render_html


def _paper(request, pk):
    return get_object_or_404(GeneratedPaper, pk=pk, institution=request.institution)


@require_cap("papers.export")
def paper_exports(request, pk):
    paper = _paper(request, pk)
    return render(request, "papers/exports.html", {"paper": paper, "kinds": ExportKind.choices, "exports": paper.exports.select_related("created_by")[:50]})


@require_cap("papers.export")
@require_POST
def generate(request, pk):
    paper = _paper(request, pk)
    kinds = KINDS if request.POST.get("kind") == "all" else [request.POST.get("kind")]
    for k in kinds:
        try:
            services.export_paper(paper, k, request.user)
            messages.success(request, f"{ExportKind(k).label} generated.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            break
    return redirect("exports:list", pk=paper.pk)


@require_cap("papers.export")
def download(request, export_id):
    exp = get_object_or_404(PaperExport.objects.select_related("paper"), pk=export_id, paper__institution=request.institution)
    name = f"{exp.paper.title[:50]}-{exp.kind}-r{exp.paper.revision_number}.pdf".replace(" ", "_").replace("/", "-")
    return FileResponse(exp.file.open("rb"), as_attachment=True, filename=name, content_type="application/pdf")


@require_cap("papers.view")
def html_preview(request, pk, kind):
    """Browser-printable HTML of any document (teachers only; the student view never contains answers)."""
    paper = _paper(request, pk)
    if kind not in KINDS:
        return HttpResponse(status=404)
    return HttpResponse(render_html(paper, kind, preview=True))
