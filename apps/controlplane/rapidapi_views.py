from apps.webhooks.views import (
    DeliveryStatsView,
    EndpointDetailView,
    EndpointListCreateView,
    EndpointRotateSecretView,
    EventDetailView,
    EventListView,
    EventReplayView,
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


class RapidEventListView(RapidAPIAuthMixin, EventListView):
    pass


class RapidEventDetailView(RapidAPIAuthMixin, EventDetailView):
    pass


class RapidEventReplayView(RapidAPIAuthMixin, EventReplayView):
    pass


class RapidDeliveryStatsView(RapidAPIAuthMixin, DeliveryStatsView):
    pass
