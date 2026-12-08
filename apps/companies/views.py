from django.contrib import messages
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import User, UserRole
from .models import Company, Membership, MembershipRole
from .permissions import recruiter_required


@recruiter_required(hr_admin_only=False)
def workspace_view(request):
    company = request.active_company
    members = Membership.objects.filter(company=company).select_related('user').order_by('role', 'user__full_name')
    return render(request, 'companies/workspace.html', {
        'company': company,
        'members': members,
        'is_hr_admin': request.active_membership.role == MembershipRole.HR_ADMIN,
        'workspace_stats': {
            'member_count': members.count(),
            'vacancy_count': company.vacancies.count(),
            'talent_pool_count': company.talent_pool_entries.count(),
            'application_count': company.applications.count(),
        },
    })


@recruiter_required(hr_admin_only=True)
@require_POST
def update_company_view(request):
    company = request.active_company
    new_name = Company.normalize_name(request.POST.get('name', ''))
    if not new_name:
        messages.error(request, 'Company name cannot be empty or whitespace only.')
        return redirect('companies:workspace')
    if len(new_name) > 180:
        messages.error(request, 'Company name must be 180 characters or fewer.')
        return redirect('companies:workspace')
    if Company.objects.filter(name__iexact=new_name).exclude(pk=company.pk).exists():
        messages.error(request, 'A company workspace with this name already exists.')
        return redirect('companies:workspace')

    company.name = new_name
    company.industry = (request.POST.get('industry') or '').strip()[:120]
    company.website = (request.POST.get('website') or '').strip()[:200]
    company.description = (request.POST.get('description') or '').strip()
    try:
        company.save()
    except (IntegrityError, ValidationError):
        messages.error(request, 'A company workspace with this name already exists.')
        return redirect('companies:workspace')

    messages.success(request, 'Company workspace details updated.')
    return redirect('companies:workspace')


@recruiter_required(hr_admin_only=True)
@require_POST
def add_team_member_view(request):
    company = request.active_company
    full_name = (request.POST.get('full_name') or '').strip()
    email = (request.POST.get('email') or '').strip().lower()
    password = request.POST.get('password') or ''
    role = request.POST.get('role') or MembershipRole.RECRUITER

    if role not in (MembershipRole.RECRUITER, MembershipRole.HR_ADMIN):
        role = MembershipRole.RECRUITER

    if not full_name or not email or not password:
        messages.error(request, 'Full name, email, and temporary password are required.')
        return redirect('companies:workspace')

    if User.objects.filter(email=email).exists():
        messages.error(request, 'A user with that email already exists.')
        return redirect('companies:workspace')

    try:
        validate_password(password)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('companies:workspace')

    with transaction.atomic():
        user = User.objects.create_user(
            email=email,
            password=password,
            full_name=full_name,
            role=UserRole.HR_ADMIN if role == MembershipRole.HR_ADMIN else UserRole.RECRUITER,
        )
        Membership.objects.create(
            user=user,
            company=company,
            role=role,
            is_active=True,
        )

    messages.success(request, f'Added {full_name} ({role}) to {company.name}.')
    return redirect('companies:workspace')
