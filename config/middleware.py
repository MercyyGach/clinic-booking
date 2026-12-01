"""
Security headers not already covered by Django's SecurityMiddleware.

PRODUCTION NOTE: this CSP is deliberately conservative (self-only) and
WILL need loosening once the real frontend build exists - e.g. adding a
CDN origin for fonts/icons, or 'unsafe-inline' removal in favor of nonces
if inline <script> blocks like the dashboard's WebSocket connector stay.
Flagged in Milestone 2 as "add once the frontend approach is finalized" -
this is a starting point, not a finished policy.
"""


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "connect-src 'self' ws: wss:; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self';"
        )
        response["Referrer-Policy"] = "same-origin"
        response["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        return response
