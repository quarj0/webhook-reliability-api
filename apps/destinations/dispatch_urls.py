from django.urls import path

from apps.destinations.dispatch_policy import DestinationDispatchPolicyView
from apps.destinations.receiver_disposition import ReceiverDispositionView

urlpatterns = [
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/"
        "events/<uuid:event_id>/receiver-disposition/",
        ReceiverDispositionView.as_view(), name="control-v2-destination-receiver-disposition",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/delivery-policy/",
        DestinationDispatchPolicyView.as_view(),
        name="control-v2-destination-dispatch-policy",
    ),
]
