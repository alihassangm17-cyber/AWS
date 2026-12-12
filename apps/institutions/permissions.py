"""Role -> capability matrix. The single source of truth for authorisation."""
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from .models import Role

O, A, T, R = Role.OWNER, Role.ADMIN, Role.TEACHER, Role.REVIEWER

CAPABILITIES = {
    "institution.manage": {O, A},
    "users.manage": {O, A},
    "questions.view": {O, A, T, R},
    "questions.write": {O, A, T},
    "questions.review": {O, A, R},
    "imports.run": {O, A, T},
    "blueprints.manage": {O, A, T},
    "papers.view": {O, A, T, R},
    "papers.generate": {O, A, T},
    "papers.edit": {O, A, T},
    "papers.export": {O, A, T},
    "design.manage": {O, A, T},
}


def role_has(role, capability):
    return role in CAPABILITIES.get(capability, set())


def request_can(request, capability):
    user = request.user
    if not user.is_authenticated or getattr(request, "institution", None) is None:
        return False
    if user.is_platform_admin:
        return True
    return role_has(getattr(request, "role", None), capability)


def require_cap(capability):
    """View decorator: login + active institution + capability."""

    def deco(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect(f"/accounts/login/?next={request.path}")
            if request.institution is None:
                return redirect("institutions:no_workspace")
            if not request_can(request, capability):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return deco
