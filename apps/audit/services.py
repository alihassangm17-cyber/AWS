from .models import AuditEvent


def record(actor, action, target=None, institution=None, **metadata):
    """Write an audit event. `actor` may be a user or None."""
    if institution is None and target is not None:
        institution = getattr(target, "institution", None)
        if institution is not None and not hasattr(institution, "pk"):
            institution = None
    return AuditEvent.objects.create(
        institution=institution,
        actor=actor if getattr(actor, "pk", None) else None,
        action=action,
        target_type=type(target).__name__ if target is not None else "",
        target_id=str(getattr(target, "pk", "") or ""),
        metadata=metadata,
    )
