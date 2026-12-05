"""Phone and desktop notifications (Web Push).

When the portal is installed on a phone ("Add to Home Screen") or open in a browser, a person can turn on
notifications for that device. Each in-app notification is then also sent to their devices, so it pops up
on the phone even when the app is closed. Free: browsers deliver the message (Google for Android/Chrome,
Apple for iPhone, Mozilla for Firefox) — the content is encrypted end-to-end, they can't read it.

Keys (VAPID) are created automatically the first time and kept in application_settings — nothing to set up.
"""
import base64
import hashlib
import json
import logging
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import ApplicationSetting, Notification, PushSubscription, User, utcnow

log = logging.getLogger("servicedesk.push")
_PRIV, _PUB = "push_vapid_private", "push_vapid_public"
MAX_DEVICES = 10          # per person; the oldest is dropped beyond this
_sender = None            # tests replace this with a fake


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def keys(db: Session) -> tuple[str, str]:
    """(private, public) VAPID keys, created once and stored in application_settings."""
    priv, pub = db.get(ApplicationSetting, _PRIV), db.get(ApplicationSetting, _PUB)
    if priv and pub:
        return priv.value, pub.value
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    k = ec.generate_private_key(ec.SECP256R1())
    p = _b64(k.private_numbers().private_value.to_bytes(32, "big"))
    q = _b64(k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    db.add(ApplicationSetting(key=_PRIV, value=p, description="Phone notifications: private key (keep secret)"))
    db.add(ApplicationSetting(key=_PUB, value=q, description="Phone notifications: public key"))
    db.flush()
    return p, q


def public_key(db: Session) -> str:
    k = keys(db)[1]
    db.commit()
    return k


def _hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()


def subscribe(db: Session, user_id: int, endpoint: str, p256dh: str, auth: str, device: str | None) -> None:
    """Remember this device for this person. A shared phone moves to whoever turned it on last."""
    h = _hash(endpoint)
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint_hash == h))
    if sub is None:
        sub = PushSubscription(endpoint_hash=h, endpoint=endpoint, user_id=user_id)
        db.add(sub)
    sub.user_id, sub.p256dh, sub.auth, sub.device, sub.failures = user_id, p256dh, auth, (device or "")[:160] or None, 0
    db.flush()
    extra = db.scalars(select(PushSubscription.id).where(PushSubscription.user_id == user_id)
                       .order_by(PushSubscription.created_at.desc(), PushSubscription.id.desc())
                       .offset(MAX_DEVICES)).all()
    if extra:
        db.execute(delete(PushSubscription).where(PushSubscription.id.in_(extra)))


def unsubscribe(db: Session, user_id: int, endpoint: str) -> None:
    db.execute(delete(PushSubscription).where(PushSubscription.endpoint_hash == _hash(endpoint),
                                              PushSubscription.user_id == user_id))


def has_device(db: Session, user_id: int) -> bool:
    return db.scalar(select(PushSubscription.id).where(PushSubscription.user_id == user_id).limit(1)) is not None


# ------------------------------------------------------------------ sending
def _payload(n: Notification) -> dict:
    body = (n.body or "").split("\n")[0].strip()
    return {
        "title": n.title, "body": body[:180],
        "url": "/" + (n.link or "#/notifications"),
        "tag": f"t{n.ticket_id}" if n.ticket_id else (f"k{n.task_id}" if n.task_id else f"n{n.id}"),
        "id": n.id,
    }


def _send(sub: PushSubscription, data: dict, private_key: str) -> int:
    """Send one message; returns the push service's HTTP status (201 = delivered to the push service)."""
    if _sender is not None:
        return _sender(sub, data)
    from pywebpush import WebPushException, webpush
    base = get_settings().app_base_url.rstrip("/")
    claims = {"sub": base if base.startswith("https://") else "mailto:it@visioninfraindia.com"}
    try:
        r = webpush({"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                    json.dumps(data), vapid_private_key=private_key, vapid_claims=claims, ttl=24 * 3600,
                    headers={"Urgency": "high"}, timeout=8)
        return getattr(r, "status_code", 201)
    except WebPushException as e:
        return getattr(e.response, "status_code", 500) if e.response is not None else 500
    except Exception:  # noqa: BLE001 — network trouble: try again next time
        log.exception("push send failed")
        return 500


def send_to_user(db: Session, user_id: int, data: dict) -> int:
    """Send to every device of one person now. Returns how many accepted it."""
    priv = keys(db)[0]
    ok = 0
    for sub in db.scalars(select(PushSubscription).where(PushSubscription.user_id == user_id)).all():
        status = _send(sub, data, priv)
        if status in (404, 410):          # the browser dropped this subscription (app removed, permission off)
            db.delete(sub)
        elif status < 300:
            ok += 1
            sub.failures, sub.last_sent_at = 0, utcnow()
        else:
            sub.failures += 1
            if sub.failures >= 20:        # failing for a long time: stop trying
                db.delete(sub)
    db.flush()
    return ok


def deliver_pending(db: Session, batch: int = 30) -> int:
    """Send queued notifications to people's devices. Runs right after each action (like emails)."""
    cutoff = utcnow() - timedelta(hours=6)          # never pop up something old
    db.execute(update(Notification).where(Notification.push_status == "pending", Notification.created_at < cutoff)
               .values(push_status="expired"))
    ids = list(db.scalars(select(Notification.id).where(Notification.push_status == "pending")
                          .order_by(Notification.id).limit(batch)))
    claimed = [i for i in ids if db.execute(update(Notification).where(
        Notification.id == i, Notification.push_status == "pending").values(push_status="sending")).rowcount == 1]
    db.commit()
    sent = 0
    for n in db.scalars(select(Notification).where(Notification.id.in_(claimed))).all() if claimed else []:
        u = db.get(User, n.user_id)
        delivered = send_to_user(db, n.user_id, _payload(n)) if u and u.is_active else 0
        n.push_status = "sent" if delivered else "none"
        sent += delivered
        db.commit()
    return sent
