"""
Thin wrapper around sending a Channels group message. Kept in its own
module so services.py (business logic) doesn't need to know anything
about Channels' async API - it just calls broadcast_queue_update(doctor_id)
and moves on. If the notifications milestone later wants to also fire an
SMS/email on certain transitions, it hooks in here or alongside this call,
not by teaching services.py about a second concern.
"""
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


def broadcast_queue_update(doctor_id):
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return  # Channels not configured (e.g. some test contexts) - no-op, not a crash.
    async_to_sync(channel_layer.group_send)(
        f"queue_doctor_{doctor_id}",
        {"type": "queue.update"},
    )
