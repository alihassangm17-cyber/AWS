from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.services import record
from apps.institutions.permissions import request_can, require_cap

from .models import PaperBlueprint
from .services import totals, blueprint_to_dict


@require_cap("papers.view")
def blueprint_list(request):
    items = []
    for bp in PaperBlueprint.objects.filter(institution=request.institution).select_related("curriculum_subject__grade", "curriculum_subject__subject").prefetch_related("sections"):
        disp, att = totals(blueprint_to_dict(bp))
        items.append({"bp": bp, "displayed": disp, "attemptable": att, "sections": bp.sections.all()})
    return render(request, "blueprints/list.html", {"items": items, "can_manage": request_can(request, "blueprints.manage")})


@require_cap("blueprints.manage")
@require_POST
def blueprint_delete(request, pk):
    bp = get_object_or_404(PaperBlueprint, pk=pk, institution=request.institution)
    record(request.user, "blueprint.deleted", bp, institution=request.institution, name=bp.name)
    bp.delete()
    messages.success(request, "Blueprint deleted. Papers already generated are unaffected.")
    return redirect("blueprints:list")
