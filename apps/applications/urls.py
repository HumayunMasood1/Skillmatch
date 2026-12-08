from django.urls import path
from . import views

app_name = 'applications'

urlpatterns = [
    path('apply/<int:vacancy_id>/', views.apply_to_vacancy_view, name='apply'),
    path('<int:app_id>/withdraw/', views.withdraw_application_view, name='withdraw'),
    path('<int:app_id>/status/', views.update_application_status_view, name='update_status'),
    path('pipeline/', views.recruiter_pipeline_view, name='recruiter_pipeline'),
    path('mine/', views.candidate_applications_view, name='candidate_list'),
]
