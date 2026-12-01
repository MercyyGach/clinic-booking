import time

REFRESH_EVERY = 60  # seconds


class SessionRefreshMiddleware:
    """Keeps the 15-minute inactivity timer going without a database write on every single request.

    Django's SESSION_SAVE_EVERY_REQUEST saves the session each time (every poll and every click). Here the session is only
    saved when more than a minute has passed since the last save, so being signed out after 15 idle minutes still works.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        s = request.session
        if s.get("_auth_user_id"):
            now = time.time()
            if now - s.get("_touched", 0) > REFRESH_EVERY:
                s["_touched"] = now
        return self.get_response(request)
