from django.urls import path

from . import views

urlpatterns = [
    path("live", views.live),
    path("health", views.health),
    path("examples", views.examples),
    path("patients", views.patients),
    path("patients/<str:patient_id>", views.patient_detail),
    path("search", views.search),
    path("graph/<str:node_id>", views.node_graph),
    path("chat", views.chat),
]
