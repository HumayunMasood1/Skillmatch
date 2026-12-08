from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render
from apps.companies.permissions import recruiter_required
from .models import AuditAction, AuditLog


@recruiter_required()
def audit_log_list_view(request):
    action_filter = request.GET.get('action', '')
    query = (request.GET.get('q') or '').strip()

    base_qs = AuditLog.objects.filter(company=request.active_company).select_related('actor')
    total_logs = base_qs.count()

    logs = base_qs
    if action_filter:
        logs = logs.filter(action=action_filter)
    if query:
        logs = logs.filter(
            Q(actor__full_name__icontains=query)
            | Q(target_type__icontains=query)
            | Q(target_id__icontains=query)
        )

    paginator = Paginator(logs, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'audit/log_list.html', {
        'logs': page_obj,
        'page_obj': page_obj,
        'query': query,
        'total_logs': total_logs,
        'action_filter': action_filter,
        'action_choices': AuditAction.choices,
    })
