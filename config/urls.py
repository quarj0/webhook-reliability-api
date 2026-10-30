from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

from .docs import documentation
from .health import health, readiness

urlpatterns = [
    path("", documentation, name="home"),
    path("admin/", admin.site.urls),
    path("health/", health, name="health"),
    path("ready/", readiness, name="readiness"),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", documentation, name="docs"),
    path("api/v1/", include("apps.webhooks.urls")),
    path("control/v1/", include("apps.controlplane.urls")),
    path("rapidapi/v1/", include("apps.controlplane.rapidapi_urls")),
]
