from datetime import timedelta
from django.contrib.auth import get_user_model
from django.utils import timezone


class UserActivityMiddleware:
    """Throttled activity tracker for 12-month inactive-record retention policy."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, 'user', None)
        if user and user.is_authenticated:
            now = timezone.now()
            if not user.last_activity_at or (now - user.last_activity_at) > timedelta(hours=6):
                get_user_model().objects.filter(pk=user.pk).update(last_activity_at=now)
        return response
