from django.urls import path

from apps.destinations.dispatch_policy import DestinationDispatchPolicyView

urlpatterns = [
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/delivery-policy/",
        DestinationDispatchPolicyView.as_view(),
        name="control-v2-destination-dispatch-policy",
    ),
]
