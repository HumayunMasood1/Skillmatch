from django.urls import path
from . import views

app_name = 'accounts'

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('register/recruiter/', views.register_recruiter_view, name='register_recruiter'),
    path('register/candidate/', views.register_candidate_view, name='register_candidate'),
    path('theme/', views.set_theme_view, name='set_theme'),
    path('deletion/request/', views.request_deletion_view, name='request_deletion'),
    path('deletion/cancel/', views.cancel_deletion_view, name='cancel_deletion'),
]
