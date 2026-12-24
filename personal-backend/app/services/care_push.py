"""Opt-in Web Push. Endpoint and payload are deliberately constrained."""

import os
from urllib.parse import urlsplit

from . import steward_store as db


def public_key():
    if os.getenv("CARE_VAPID_PRIVATE_KEY") and os.getenv("CARE_VAPID_SUBJECT"):
        return os.getenv("CARE_VAPID_PUBLIC_KEY", "")
    return ""


def valid_endpoint(url):
    try:
        target = urlsplit(url)
        host = target.hostname or ""
    except ValueError:
        return False
    approved = host in (
        "fcm.googleapis.com",
        "push.services.mozilla.com",
        "updates.push.services.mozilla.com",
        "web.push.apple.com",
    ) or host.endswith(".notify.windows.com")
    return approved and target.scheme == "https" and target.netloc == host and bool(target.path.strip("/"))


def send(uid, subscription, mid):
    if not public_key() or not valid_endpoint(subscription["endpoint"]):
        return
    try:
        from pywebpush import webpush

        webpush(
            subscription_info=subscription,
            data=db.dump({"id": mid}),
            vapid_private_key=os.environ["CARE_VAPID_PRIVATE_KEY"],
            vapid_claims={"sub": os.environ["CARE_VAPID_SUBJECT"]},
            timeout=5,
            ttl=120,
        )
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", 0)
        if status in (429, 503):
            return "retry"
        if status in (404, 410):
            with db.transaction() as c:
                db.execute(
                    c,
                    "DELETE FROM care_devices WHERE endpoint=:e AND user_id=:u",
                    dict(e=subscription["endpoint"], u=uid),
                )
        return False
    return True
