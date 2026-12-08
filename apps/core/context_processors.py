from apps.accounts.models import ThemeChoice
from apps.companies.permissions import get_active_membership


VALID_THEMES = {choice[0] for choice in ThemeChoice.choices}


def theme_and_tenant_context(request):
    theme = request.session.get('active_theme', ThemeChoice.SIGNATURE)
    user = getattr(request, 'user', None)
    membership = None
    company = None

    if user and user.is_authenticated:
        if user.theme_preference in VALID_THEMES:
            theme = user.theme_preference
        if user.is_recruiter_side:
            membership = get_active_membership(user)
            company = membership.company if membership else None

    if theme not in VALID_THEMES:
        theme = ThemeChoice.SIGNATURE

    return {
        'active_theme': theme,
        'active_membership': membership,
        'active_company': company,
        'theme_choices': ThemeChoice.choices,
    }
