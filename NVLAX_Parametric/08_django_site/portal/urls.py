from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("report/latest/", views.report_latest, name="report_latest"),
    path("report/latest-ppt/", views.report_latest_ppt, name="report_latest_ppt"),
    path("report/pet-sicc/", views.report_pet_latest, name="report_pet_latest"),
    path("report/sort-cdyn/", views.report_sort_cdyn_latest, name="report_sort_cdyn_latest"),
    path("api/tps/", views.api_tps),
    path("api/columns/", views.api_columns),
    path("api/units/", views.api_units),
    path("api/summary/", views.api_summary),
    path("api/scatter/", views.api_scatter),
    path("api/comments/", views.api_comments),
    path("api/comments/<int:pk>/", views.api_comment_delete),
    path("health/", views.health),
    path("request-access/", views.request_access),
    path("access/", views.access_page),
    path("api/access/", views.api_access),
    path("api/access/add/", views.api_access_add),
    path("api/access/remove/", views.api_access_remove),
    path("api/access/decide/", views.api_access_decide),
]
