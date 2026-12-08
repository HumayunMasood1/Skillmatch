from .models import AuditLog


def record_audit(
    *,
    action: str,
    target_type: str,
    target_id,
    actor=None,
    company=None,
    metadata: dict | None = None,
) -> AuditLog:
    """Persist an audit trail event without storing unnecessary personal data."""
    safe_meta = {}
    blocked_keys = {'email', 'phone', 'full_name', 'name', 'address', 'password', 'resume_text'}
    for k, v in (metadata or {}).items():
        if str(k).lower() not in blocked_keys:
            safe_meta[k] = v

    return AuditLog.objects.create(
        company=company,
        actor=actor if (actor and getattr(actor, 'is_authenticated', False)) else None,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        metadata_json=safe_meta,
    )
