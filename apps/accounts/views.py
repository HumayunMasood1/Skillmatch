from datetime import timedelta
import json
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.audit.models import AuditAction
from apps.audit.services import record_audit
from apps.candidates.models import CandidateProfile
from apps.companies.models import Company, Membership, MembershipRole
from .forms import CandidateRegistrationForm, EmailLoginForm, RecruiterRegistrationForm
from .models import ThemeChoice, User, UserRole


def login_view(request):
    if request.user.is_authenticated:
        return redirect('core:dashboard')
    form = EmailLoginForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.cleaned_data['user']
        login(request, user)
        request.session['active_theme'] = user.theme_preference
        return redirect('core:dashboard')
    return render(request, 'accounts/login.html', {'form': form})


@require_POST
def logout_view(request):
    logout(request)
    return redirect('core:landing')


def register_recruiter_view(request):
    if request.user.is_authenticated:
        return redirect('core:dashboard')
    form = RecruiterRegistrationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    email=form.cleaned_data['email'],
                    password=form.cleaned_data['password'],
                    full_name=form.cleaned_data['full_name'],
                    role=UserRole.HR_ADMIN,
                    theme_preference=request.session.get('active_theme', ThemeChoice.SIGNATURE),
                )
                company = Company.objects.create(
                    name=form.cleaned_data['company_name'],
                    industry=form.cleaned_data.get('industry', ''),
                )
                Membership.objects.create(
                    user=user,
                    company=company,
                    role=MembershipRole.HR_ADMIN,
                    is_active=True,
                )
            login(request, user)
            messages.success(request, f'Workspace created for {company.name}.')
            return redirect('core:dashboard')
        except IntegrityError:
            if Company.objects.filter(name__iexact=form.cleaned_data['company_name']).exists():
                form.add_error('company_name', 'A company workspace with this name already exists.')
            elif User.objects.filter(email=form.cleaned_data['email']).exists():
                form.add_error('email', 'An account with this email already exists.')
            else:
                form.add_error(None, 'Unable to create workspace due to a concurrent registration conflict. Please try again.')
    return render(request, 'accounts/register_recruiter.html', {'form': form})


def register_candidate_view(request):
    if request.user.is_authenticated:
        return redirect('core:dashboard')
    form = CandidateRegistrationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            user = User.objects.create_user(
                email=form.cleaned_data['email'],
                password=form.cleaned_data['password'],
                full_name=form.cleaned_data['full_name'],
                role=UserRole.CANDIDATE,
                theme_preference=request.session.get('active_theme', ThemeChoice.SIGNATURE),
            )
            existing_unlinked = CandidateProfile.objects.filter(
                user__isnull=True, email__iexact=user.email, is_anonymized=False
            ).first()
            if not existing_unlinked:
                CandidateProfile.objects.create(
                    user=user,
                    full_name=user.full_name,
                    email=user.email,
                    consent_given=True,
                    consent_updated_at=timezone.now(),
                )
        login(request, user)
        if existing_unlinked:
            messages.info(
                request,
                'An existing HR-uploaded profile matches your email. Verify ownership on the Link Profile page to connect it.',
            )
            return redirect('candidates:link_profile')
        messages.success(request, 'Candidate account created. Complete your profile or upload a resume.')
        return redirect('core:dashboard')
    return render(request, 'accounts/register_candidate.html', {'form': form})


@require_POST
def set_theme_view(request):
    valid = {choice[0] for choice in ThemeChoice.choices}
    theme = None
    if request.content_type == 'application/json':
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
            theme = payload.get('theme')
        except json.JSONDecodeError:
            theme = None
    else:
        theme = request.POST.get('theme')

    if theme not in valid:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.content_type == 'application/json':
            return JsonResponse({'error': 'Invalid theme selection.'}, status=400)
        messages.error(request, 'Invalid theme selected.')
        return redirect('core:settings')

    request.session['active_theme'] = theme
    if request.user.is_authenticated:
        User.objects.filter(pk=request.user.pk).update(theme_preference=theme)
        request.user.theme_preference = theme

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.content_type == 'application/json':
        return JsonResponse({'theme': theme, 'status': 'saved'})

    messages.success(request, 'Theme preference updated.')
    next_url = request.POST.get('next') or ''
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    return redirect('core:settings')


@login_required
@require_POST
def request_deletion_view(request):
    now = timezone.now()
    scheduled = now + timedelta(days=30)
    User.objects.filter(pk=request.user.pk).update(
        deletion_requested_at=now,
        deletion_scheduled_for=scheduled,
    )
    record_audit(
        action=AuditAction.DELETION_REQUESTED,
        target_type='User',
        target_id=request.user.pk,
        actor=request.user,
        metadata={'scheduled_for': scheduled.isoformat()},
    )
    messages.warning(
        request,
        f'Account and data deletion scheduled for {scheduled.strftime("%Y-%m-%d")}. You may cancel before then in Settings.',
    )
    return redirect('core:settings')


@login_required
@require_POST
def cancel_deletion_view(request):
    User.objects.filter(pk=request.user.pk).update(
        deletion_requested_at=None,
        deletion_scheduled_for=None,
    )
    messages.success(request, 'Scheduled account deletion has been canceled.')
    return redirect('core:settings')
