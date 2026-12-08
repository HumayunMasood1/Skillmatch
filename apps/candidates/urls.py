from django.urls import path
from . import views

app_name = 'candidates'

urlpatterns = [
    path('profile/', views.candidate_profile_edit_view, name='profile_edit'),
    path('resume/', views.candidate_resume_manage_view, name='resume_manage'),
    path('insights/', views.candidate_skill_insights_view, name='skill_insights'),
    path('link-profile/', views.link_existing_profile_view, name='link_profile'),
    path('pool/', views.talent_pool_list_view, name='talent_pool'),
    path('pool/<int:pool_entry_id>/', views.recruiter_candidate_detail_view, name='recruiter_detail'),
    path('pool/<int:pool_entry_id>/assign/', views.assign_pool_candidate_to_vacancy_view, name='assign_vacancy'),
    path('<int:profile_id>/resume/', views.download_resume_view, name='download_resume'),
]
