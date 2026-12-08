from django.urls import path
from . import views

app_name = 'resumes'

urlpatterns = [
    path('', views.upload_history_view, name='history'),
    path('bulk/', views.bulk_upload_view, name='bulk_upload'),
    path('batches/<uuid:batch_id>/', views.batch_detail_view, name='batch_detail'),
    path('batches/<uuid:batch_id>/status/', views.batch_status_api_view, name='batch_status_api'),
    path('batches/<uuid:batch_id>/retry-dispatch/', views.retry_batch_dispatch_view, name='retry_batch_dispatch'),
    path('batches/<uuid:batch_id>/retry-failed/', views.retry_failed_batch_files_view, name='retry_failed_batch'),
    path('batches/<uuid:batch_id>/recover-stale/', views.recover_stale_batch_view, name='recover_stale_batch'),
    path('logs/<int:log_id>/retry/', views.retry_single_resume_view, name='retry_single_log'),
]
