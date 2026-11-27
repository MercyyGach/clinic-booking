"""Africa's Talking SMS. Plain HTTPS, no extra packages.

Sandbox (AT_USERNAME=sandbox) uses the legacy endpoint; live accounts with a sender ID use the bulk endpoint.
Sending never raises: a failed text must never stop a booking, a code or a cancellation.
"""
import json
import logging
import urllib.parse
import urllib.request

from django.conf import settings

log = logging.getLogger(__name__)
LEGACY_URL = "https://api.africastalking.com/version1/messaging"
BULK_URL = "https://api.africastalking.com/version1/messaging/bulk"
OK = {100, 101, 102}  # processed, sent, queued


def configured():
    return bool(settings.AT_USERNAME and settings.AT_API_KEY)


def send(phone, message):
    """Returns (ok, detail)."""
    if not configured():
        return False, "SMS not configured"
    use_bulk = settings.AT_USERNAME != "sandbox" and bool(settings.AT_SENDER_ID)
    if use_bulk:
        url = BULK_URL
        form = {"username": settings.AT_USERNAME, "phoneNumber": [phone], "message": message, "senderId": settings.AT_SENDER_ID, "bulkSMSMode": 1}
    else:
        url = LEGACY_URL
        form = {"username": settings.AT_USERNAME, "to": phone, "message": message, "bulkSMSMode": 1}
        if settings.AT_SENDER_ID and settings.AT_USERNAME != "sandbox":
            form["from"] = settings.AT_SENDER_ID
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form, doseq=True).encode(), method="POST",
                                 headers={"apiKey": settings.AT_API_KEY, "Accept": "application/json",
                                          "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode() or "{}")
        recipients = data.get("SMSMessageData", {}).get("Recipients", [])
        if recipients and all(x.get("statusCode") in OK for x in recipients):
            return True, recipients[0].get("status", "Sent")
        detail = recipients[0].get("status", "Rejected") if recipients else data.get("SMSMessageData", {}).get("Message", "No recipients accepted")
        log.warning("SMS not accepted: %s", detail)
        return False, detail
    except Exception as e:  # network trouble, bad key, bad JSON...
        log.warning("SMS failed: %s", type(e).__name__)
        return False, type(e).__name__
