from apps.webhooks.views import (
    EndpointDetailView,
    EndpointListCreateView,
    EndpointRotateSecretView,
    ProjectDetailView,
    UsageView,
)

from .authentication import RapidAPIAuthentication


class RapidAPIAuthMixin:
    authentication_classes = [RapidAPIAuthentication]


class RapidProjectDetailView(RapidAPIAuthMixin, ProjectDetailView):
    pass


class RapidUsageView(RapidAPIAuthMixin, UsageView):
    pass


class RapidEndpointListCreateView(RapidAPIAuthMixin, EndpointListCreateView):
    pass


class RapidEndpointDetailView(RapidAPIAuthMixin, EndpointDetailView):
    pass


class RapidEndpointRotateSecretView(RapidAPIAuthMixin, EndpointRotateSecretView):
    pass
