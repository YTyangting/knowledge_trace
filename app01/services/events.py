import json
from datetime import timedelta
from functools import lru_cache

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from app01.models import OutboxEvent


def add_outbox_event(*, topic, event_type, aggregate_type, aggregate_id, event_key, payload):
    # The event experiment is retained in source, but the current monolith does
    # not write outbox rows unless an operator explicitly enables Kafka.
    if not settings.KAFKA_ENABLED:
        return None
    return OutboxEvent.objects.create(
        topic=topic,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=str(aggregate_id),
        event_key=str(event_key),
        payload=payload,
    )


@lru_cache(maxsize=1)
def get_kafka_producer():
    # Keep the optional event-bus experiment out of the default runtime image.
    # An operator who explicitly enables it must also install confluent-kafka.
    from confluent_kafka import Producer

    return Producer({
        'bootstrap.servers': settings.KAFKA_BOOTSTRAP_SERVERS,
        'client.id': settings.KAFKA_CLIENT_ID,
        'enable.idempotence': True,
        'acks': 'all',
    })


def publish_pending_events(limit=100):
    if not settings.KAFKA_ENABLED:
        return {'published': 0, 'failed': 0, 'disabled': True}

    now = timezone.now()
    stale_before = now - timedelta(minutes=5)
    with transaction.atomic():
        events = list(
            OutboxEvent.objects.select_for_update(skip_locked=True)
            .filter(
                Q(status=OutboxEvent.Status.PENDING)
                | Q(status=OutboxEvent.Status.PROCESSING, updated_at__lt=stale_before)
            )
            .order_by('created_at')[:limit]
        )
        OutboxEvent.objects.filter(event_id__in=[event.event_id for event in events]).update(
            status=OutboxEvent.Status.PROCESSING,
            updated_at=now,
        )

    if not events:
        return {'published': 0, 'failed': 0, 'disabled': False}

    producer = get_kafka_producer()
    published = 0
    failed = 0
    for event in events:
        try:
            delivery_errors = []

            def delivery_report(error, _message):
                if error is not None:
                    delivery_errors.append(str(error))

            message = {
                'event_id': str(event.event_id),
                'event_type': event.event_type,
                'aggregate_type': event.aggregate_type,
                'aggregate_id': event.aggregate_id,
                'occurred_at': event.created_at.isoformat(),
                'data': event.payload,
            }
            producer.produce(
                event.topic,
                key=event.event_key.encode('utf-8'),
                value=json.dumps(message, ensure_ascii=False).encode('utf-8'),
                callback=delivery_report,
            )
            undelivered = producer.flush(5)
            if undelivered or delivery_errors:
                detail = delivery_errors[0] if delivery_errors else f'{undelivered} message(s) undelivered'
                raise RuntimeError(detail)
            OutboxEvent.objects.filter(event_id=event.event_id).update(
                status=OutboxEvent.Status.PUBLISHED,
                published_at=timezone.now(),
                attempts=event.attempts + 1,
                last_error='',
                updated_at=timezone.now(),
            )
            published += 1
        except Exception as exc:
            OutboxEvent.objects.filter(event_id=event.event_id).update(
                status=OutboxEvent.Status.PENDING,
                attempts=event.attempts + 1,
                last_error=str(exc)[:2000],
                updated_at=timezone.now(),
            )
            failed += 1
    return {'published': published, 'failed': failed, 'disabled': False}
