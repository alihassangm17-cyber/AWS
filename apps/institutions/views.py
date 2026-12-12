from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.models import AuditEvent
from apps.audit.services import record
from apps.branding.services import ensure_default_profiles, get_branding

from .forms import AddMemberForm, InstitutionProfileForm
from .models import AssetKind, InstitutionMembership, MediaAsset, Role
from .permissions import require_cap, request_can
from .services import store_image_asset

User = get_user_model()


@login_required
def dashboard(request):
    if request.institution is None:
        return redirect("institutions:no_workspace")
    from apps.papers.models import GeneratedPaper
    from apps.question_bank.models import Question, Status
    from apps.blueprints.models import PaperBlueprint

    inst = request.institution
    ctx = {
        "question_count": Question.objects.visible_to(inst).count(),
        "published_count": Question.objects.visible_to(inst).filter(status__in=Status.GENERATOR_ELIGIBLE).count(),
        "blueprint_count": PaperBlueprint.objects.filter(institution=inst).count(),
        "paper_count": GeneratedPaper.objects.filter(institution=inst).count(),
        "recent_papers": GeneratedPaper.objects.filter(institution=inst).order_by("-updated_at")[:5],
        "activity": AuditEvent.objects.filter(institution=inst).select_related("actor")[:10],
    }
    return render(request, "dashboard/index.html", ctx)


@login_required
def no_workspace(request):
    return render(request, "institutions/no_workspace.html", status=403)


@login_required
@require_POST
def switch(request, institution_id):
    m = InstitutionMembership.objects.filter(user=request.user, institution_id=institution_id, is_active=True).first()
    if not m and not request.user.is_platform_admin:
        raise PermissionDenied
    request.session["active_institution_id"] = str(institution_id)
    return redirect("dashboard")


@require_cap("institution.manage")
def settings_view(request):
    inst = request.institution
    branding = get_branding(inst)
    ensure_default_profiles(inst)
    form = InstitutionProfileForm(request.POST or None, request.FILES or None, instance=inst,
                                  initial={"header_text": branding.header_text, "footer_text": branding.footer_text})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            branding.header_text = form.cleaned_data["header_text"]
            branding.footer_text = form.cleaned_data["footer_text"]
            upload = form.cleaned_data.get("logo")
            try:
                if upload:
                    branding.logo = store_image_asset(institution=inst, uploaded_file=upload, kind=AssetKind.LOGO, user=request.user)
            except ValidationError as exc:
                form.add_error("logo", exc)
                transaction.set_rollback(True)
            else:
                branding.save()
                record(request.user, "institution.updated", inst)
                messages.success(request, "Institution settings saved.")
                return redirect("institutions:settings")
    return render(request, "institutions/settings.html", {"form": form, "branding": branding})


@require_cap("users.manage")
def users(request):
    inst = request.institution
    can_owner = request.role == Role.OWNER or request.user.is_platform_admin
    form = AddMemberForm(request.POST or None, can_assign_owner=can_owner)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            user = form.existing_user or User.objects.create_user(d["email"], d["password"], full_name=d["full_name"])
            _, created = InstitutionMembership.objects.get_or_create(user=user, institution=inst, defaults={"role": d["role"]})
            if not created:
                messages.error(request, "That user is already a member.")
            else:
                record(request.user, "membership.added", inst, email=user.email, role=d["role"])
                messages.success(request, f"Added {user.email}.")
        return redirect("institutions:users")
    members = InstitutionMembership.objects.filter(institution=inst).select_related("user").order_by("user__email")
    return render(request, "institutions/users.html", {"form": form, "members": members, "roles": Role.choices, "can_owner": can_owner})


@require_cap("users.manage")
@require_POST
def member_update(request, membership_id):
    m = get_object_or_404(InstitutionMembership, pk=membership_id, institution=request.institution)
    can_owner = request.role == Role.OWNER or request.user.is_platform_admin
    if m.role == Role.OWNER and not can_owner:
        raise PermissionDenied
    if request.POST.get("action") == "remove":
        if m.role == Role.OWNER and InstitutionMembership.objects.filter(institution=m.institution, role=Role.OWNER, is_active=True).count() <= 1:
            messages.error(request, "An institution needs at least one owner.")
        else:
            m.delete()
            record(request.user, "membership.removed", request.institution, email=m.user.email)
    else:
        role = request.POST.get("role")
        if role not in Role.values or (role == Role.OWNER and not can_owner):
            raise PermissionDenied
        if m.role == Role.OWNER and role != Role.OWNER and InstitutionMembership.objects.filter(institution=m.institution, role=Role.OWNER, is_active=True).count() <= 1:
            messages.error(request, "An institution needs at least one owner.")
        else:
            m.role = role
            m.save(update_fields=["role"])
            record(request.user, "membership.role_changed", request.institution, email=m.user.email, role=role)
    return redirect("institutions:users")


@login_required
def asset(request, asset_id):
    """Authorised download of a private image asset (same institution only)."""
    if request.institution is None:
        raise Http404
    a = get_object_or_404(MediaAsset, pk=asset_id, institution=request.institution)
    return FileResponse(a.file.open("rb"), content_type=a.content_type,
                        headers={"X-Content-Type-Options": "nosniff", "Content-Disposition": "inline"})
