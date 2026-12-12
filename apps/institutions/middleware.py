from .models import Institution, InstitutionMembership


class ActiveInstitutionMiddleware:
    """Sets request.institution / request.membership / request.role."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.institution = None
        request.membership = None
        request.role = None
        user = request.user
        if user.is_authenticated:
            wanted = request.session.get("active_institution_id")
            memberships = list(
                InstitutionMembership.objects.filter(user=user, is_active=True, institution__is_active=True)
                .select_related("institution")
                .order_by("created_at")
            )
            chosen = next((m for m in memberships if str(m.institution_id) == wanted), None) or (
                memberships[0] if memberships else None
            )
            if chosen:
                request.membership, request.institution, request.role = chosen, chosen.institution, chosen.role
            elif user.is_platform_admin and wanted:
                inst = Institution.objects.filter(pk=wanted, is_active=True).first()
                request.institution = inst
        return self.get_response(request)
