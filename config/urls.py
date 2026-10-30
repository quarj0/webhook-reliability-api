from django.contrib import admin
from django.urls import include, path
from django.views.generic import TemplateView
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.ingress.views import IncomingWebhookView

from .health import health, operational_status, readiness

urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health, name="health"),
    path("ready/", readiness, name="readiness"),
    path("status/", operational_status, name="operational-status"),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", TemplateView.as_view(template_name="docs/index.html"), name="docs"),
    path(
        "docs/swagger/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
    path("api/v1/", include("apps.webhooks.urls")),
    path("api/v1/", include("apps.ingress.urls")),
    path("ingest/v1/<uuid:source_id>/", IncomingWebhookView.as_view(), name="ingress-receiver"),
    path("control/v1/", include("apps.controlplane.urls")),
    path("rapidapi/v1/", include("apps.controlplane.rapidapi_urls")),
]
