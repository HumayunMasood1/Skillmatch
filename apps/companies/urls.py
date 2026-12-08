from django.urls import path
from . import views

app_name = 'companies'

urlpatterns = [
    path('workspace/', views.workspace_view, name='workspace'),
    path('workspace/update/', views.update_company_view, name='update_company'),
    path('workspace/members/add/', views.add_team_member_view, name='add_member'),
]
