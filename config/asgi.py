"""
ASGI entrypoint. This is what actually serves the app in every environment,
because Channels (real-time queue/doctor-availability updates) requires an
async server - run this with daphne/uvicorn, not `manage.py runserver` in
production.

websocket_urlpatterns is populated now that the queue-management milestone
has a real consumer to route to (see apps.queue_management.routing) -
it was deliberately left empty in Milestone 1 rather than routed to
nothing.
"""
import os

import django
from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
django.setup()

django_asgi_app = get_asgi_application()

# Imported after django.setup() - the routing module imports consumers,
# which import models, which aren't available until the app registry is
# ready. Importing this at module top (before setup()) is a classic
# Channels footgun that raises AppRegistryNotReady.
from apps.queue_management.routing import websocket_urlpatterns  # noqa: E402

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        # AuthMiddlewareStack reads the session cookie the same way
        # Django's own session auth does, so scope["user"] in the
        # consumer is the real logged-in user, not an anonymous stand-in -
        # this is what makes QueueConsumer's role-based authorization
        # possible at all.
        "websocket": AuthMiddlewareStack(URLRouter(websocket_urlpatterns)),
    }
)
