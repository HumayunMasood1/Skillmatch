from django.urls import path
from . import views

app_name = 'vacancies'

urlpatterns = [
    path('', views.vacancy_list_view, name='list'),
    path('create/', views.vacancy_create_view, name='create'),
    path('<int:pk>/', views.vacancy_detail_view, name='detail'),
    path('<int:pk>/edit/', views.vacancy_edit_view, name='edit'),
    path('<int:pk>/publish/', views.vacancy_publish_view, name='publish'),
    path('<int:pk>/close/', views.vacancy_close_view, name='close'),
    path('<int:pk>/rankings/', views.vacancy_rankings_view, name='rankings'),
    path('<int:pk>/compare/', views.vacancy_compare_view, name='compare'),
]
