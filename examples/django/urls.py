"""Include this URL in your own Django URL configuration."""

from django.urls import path

from .views import receive_webhook

urlpatterns = [
    path("api/webhooks/reliability/", receive_webhook, name="receive-webhook"),
]
