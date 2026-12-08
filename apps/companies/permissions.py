from functools import wraps
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from .models import Membership, MembershipRole


def get_active_membership(user):
    if not user or not user.is_authenticated:
        return None
    return (
        Membership.objects.select_related('company')
        .filter(user=user, is_active=True, company__is_active=True)
        .order_by('id')
        .first()
    )


def get_active_company(user):
    membership = get_active_membership(user)
    return membership.company if membership else None


def recruiter_required(hr_admin_only=False):
    """Enforces authenticated company membership for recruiter/HR Admin endpoints."""
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('accounts:login')
            if not request.user.is_recruiter_side:
                raise PermissionDenied('Recruiter or HR Administrator access required.')
            membership = get_active_membership(request.user)
            if not membership:
                raise PermissionDenied('No active company membership found.')
            if hr_admin_only and membership.role != MembershipRole.HR_ADMIN:
                raise PermissionDenied('HR Administrator permission required for this action.')
            request.active_membership = membership
            request.active_company = membership.company
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator


def candidate_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        if not request.user.is_candidate:
            raise PermissionDenied('Candidate account required.')
        return view_func(request, *args, **kwargs)
    return _wrapped
