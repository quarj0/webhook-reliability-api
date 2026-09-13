from django.db import transaction
from rest_framework import status
from rest_framework.generics import ListCreateAPIView, RetrieveAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Endpoint, Event
from .permissions import HasServiceAPIKey
from .serializers import EndpointSerializer, EventCreateSerializer, EventSerializer
from .tasks import deliver_event


class EndpointListCreateView(ListCreateAPIView):
    permission_classes = [HasServiceAPIKey]
    queryset = Endpoint.objects.all()
    serializer_class = EndpointSerializer


class EventListView(ListCreateAPIView):
    permission_classes = [HasServiceAPIKey]
    queryset = Event.objects.select_related("endpoint").prefetch_related("attempts").all()

    def get_serializer_class(self):
        if self.request.method == "POST":
            return EventCreateSerializer
        return EventSerializer

    def create(self, request, *args, **kwargs):
        serializer = EventCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        idempotency_key = request.headers.get("Idempotency-Key", "").strip() or None
        if idempotency_key and len(idempotency_key) > 255:
            return Response(
                {"detail": "Idempotency-Key must be 255 characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            if idempotency_key:
                event, created = Event.objects.get_or_create(
                    endpoint=validated["endpoint"],
                    idempotency_key=idempotency_key,
                    defaults={
                        "event_type": validated["event_type"],
                        "payload": validated["payload"],
                    },
                )
            else:
                event = Event.objects.create(**validated)
                created = True

            if created:
                transaction.on_commit(lambda: deliver_event.delay(str(event.id)))

        output = EventSerializer(event, context={"request": request})
        return Response(
            output.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class EventDetailView(RetrieveAPIView):
    permission_classes = [HasServiceAPIKey]
    queryset = Event.objects.select_related("endpoint").prefetch_related("attempts")
    serializer_class = EventSerializer
    lookup_field = "id"


class DeliveryStatsView(APIView):
    permission_classes = [HasServiceAPIKey]

    def get(self, request):
        total = Event.objects.count()
        delivered = Event.objects.filter(status=Event.Status.DELIVERED).count()
        failed = Event.objects.filter(status=Event.Status.FAILED).count()
        pending = Event.objects.filter(
            status__in=[Event.Status.PENDING, Event.Status.DELIVERING]
        ).count()
        return Response(
            {
                "events": {
                    "total": total,
                    "delivered": delivered,
                    "failed": failed,
                    "pending": pending,
                }
            }
        )
