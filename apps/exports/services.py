"""PDFExportService, part 2: persist exports."""
import hashlib

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile

from apps.audit.services import record

from .models import ExportKind, PaperExport
from .pdf_service import PDFRenderError, render_pdf
from .rendering import render_html


def export_paper(paper, kind, user):
    """Render one document of a FINALIZED paper to PDF and store it with its history row."""
    if not paper.is_final:
        raise ValidationError("Finalize the paper before exporting documents.")
    if kind not in ExportKind.values:
        raise ValidationError("Unknown document type.")
    html = render_html(paper, kind)
    try:
        pdf = render_pdf(html)
    except PDFRenderError as exc:
        raise ValidationError(str(exc))
    exp = PaperExport(paper=paper, kind=kind, size=len(pdf), sha256=hashlib.sha256(pdf).hexdigest(),
                      paper_content_hash=paper.content_hash, created_by=user)
    exp.file.save(f"{kind}.pdf", ContentFile(pdf), save=False)
    exp.save()
    record(user, "paper.exported", paper, institution=paper.institution, kind=kind)
    return exp
