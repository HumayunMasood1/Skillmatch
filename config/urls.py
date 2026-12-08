from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('apps.core.urls')),
    path('accounts/', include('apps.accounts.urls')),
    path('company/', include('apps.companies.urls')),
    path('vacancies/', include('apps.vacancies.urls')),
    path('candidates/', include('apps.candidates.urls')),
    path('uploads/', include('apps.resumes.urls')),
    path('applications/', include('apps.applications.urls')),
    path('audit/', include('apps.audit.urls')),
]
