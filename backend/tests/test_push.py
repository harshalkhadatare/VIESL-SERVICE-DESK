"""Phone app + notifications: installable (manifest, service worker) and Web Push to people's devices."""
import pytest
from sqlalchemy import select

from app.models import Notification, PushSubscription
from app.services import push
from tests.conftest import EMAILS, SessionLocal, auth, make_ticket, user_id

H = {"X-Requested-With": "fetch"}
EP = "https://fcm.googleapis.com/fcm/send/abc123-device-one-xyz"
KEYS = {"p256dh": "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM",
        "auth": "tBHItJI5svbpez7KI4CCXg"}


class _Sent(list):
    code = 201


@pytest.fixture
def sent(monkeypatch):
    """Capture what would be sent to the push services."""
    out = _Sent()
    monkeypatch.setattr(push, "_sender", lambda sub, data: (out.append((sub.endpoint, data)), out.code)[1])
    return out


def test_app_files_are_valid():
    import json
    from pathlib import Path
    fe = Path(__file__).resolve().parents[2] / "frontend"
    j = json.loads((fe / "manifest.webmanifest").read_text())
    assert j["display"] == "standalone" and j["start_url"].startswith("/") and j["short_name"] == "Service Desk"
    assert {i["sizes"] for i in j["icons"]} >= {"192x192", "512x512"} and any(i["purpose"] == "maskable" for i in j["icons"])
    for icon in j["icons"]:
        assert (fe / icon["src"].removeprefix("/static/")).exists()
    sw = (fe / "sw.js").read_text()
    assert 'addEventListener("push"' in sw and 'addEventListener("notificationclick"' in sw
    assert (fe / "offline.html").exists() and 'rel="manifest"' in (fe / "index.html").read_text()
    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text()
    assert '"/sw.js"' in src and '"/manifest.webmanifest"' in src


def test_key_is_created_once_and_kept(client):
    k1 = client.get("/api/v1/push/key", headers=auth("employee")).json()["public_key"]
    k2 = client.get("/api/v1/push/key", headers=auth("admin")).json()["public_key"]
    assert k1 == k2 and len(k1) > 80                       # 65-byte P-256 public key, base64url
    assert client.get("/api/v1/push/key").status_code == 401


def test_subscribe_send_and_sign_out(client, sent):
    emp = auth("employee")
    assert client.post("/api/v1/push/subscribe", headers=emp, json={"endpoint": "http://bad", "keys": KEYS}).status_code == 422
    assert client.post("/api/v1/push/subscribe", headers=emp, json={"endpoint": EP, "keys": KEYS}).status_code == 204
    assert client.get("/api/v1/push/status", headers=emp).json()["devices"] == 1
    # IT replies → the employee's phone gets it (sent right after the action, like emails)
    t = make_ticket(client)
    sent.clear()
    client.post(f"/api/v1/tickets/{t['number']}/comments", headers=auth("admin"), json={"body": "Please restart it"})
    mine = [d for ep, d in sent if ep == EP]
    assert mine, sent
    assert t["number"] in mine[-1]["title"] and mine[-1]["url"] == f"/#/tickets/{t['number']}"
    with SessionLocal() as db:
        n = db.scalar(select(Notification).where(Notification.user_id == user_id(EMAILS["employee"]))
                      .order_by(Notification.id.desc()))
        assert n.push_status == "sent"
    # internal notes never reach the employee's phone
    sent.clear()
    client.post(f"/api/v1/tickets/{t['number']}/comments", headers=auth("admin"), json={"body": "x", "is_internal": True})
    assert not [1 for ep, _ in sent if ep == EP]
    # test button
    assert client.post("/api/v1/push/test", headers=emp).json()["delivered"] == 1
    # turning it off on this phone
    client.post("/api/v1/push/unsubscribe", headers=emp, json={"endpoint": EP})
    assert client.get("/api/v1/push/status", headers=emp).json()["devices"] == 0
    assert client.post("/api/v1/push/test", headers=emp).status_code == 422


def test_no_device_no_push_and_gone_devices_removed(client, sent):
    t = make_ticket(client)
    sent.clear()
    client.post(f"/api/v1/tickets/{t['number']}/comments", headers=auth("admin"), json={"body": "hello"})
    with SessionLocal() as db:
        n = db.scalar(select(Notification).where(Notification.user_id == user_id(EMAILS["employee"]))
                      .order_by(Notification.id.desc()))
        assert n.push_status is None                      # nobody to send to: nothing queued
    # a phone where the app was removed: the push service answers 410 → forget it
    client.post("/api/v1/push/subscribe", headers=auth("employee"), json={"endpoint": EP + "-gone", "keys": KEYS})
    sent.code = 410
    client.post(f"/api/v1/tickets/{t['number']}/comments", headers=auth("admin"), json={"body": "again"})
    with SessionLocal() as db:
        assert db.scalar(select(PushSubscription).where(PushSubscription.endpoint_hash == push._hash(EP + "-gone"))) is None


def test_shared_phone_moves_to_who_signed_in_last(client, sent):
    client.post("/api/v1/push/subscribe", headers=auth("employee"), json={"endpoint": EP + "-shared", "keys": KEYS})
    client.post("/api/v1/push/subscribe", headers=auth("admin"), json={"endpoint": EP + "-shared", "keys": KEYS})
    with SessionLocal() as db:
        rows = db.scalars(select(PushSubscription).where(PushSubscription.endpoint_hash == push._hash(EP + "-shared"))).all()
        assert len(rows) == 1 and rows[0].user_id == user_id(EMAILS["admin"])


def test_logout_with_endpoint_removes_device(client, sent):
    r = client.post("/api/v1/auth/login", json={"email": "D-EMP02", "password": "Vision@Demo2026"}, headers=H)
    if r.status_code != 200:
        pytest.skip("demo user not seeded in this test database")
    tok = {**H, "Authorization": "Bearer " + r.json()["access_token"]}
    client.post("/api/v1/push/subscribe", headers=tok, json={"endpoint": EP + "-out", "keys": KEYS})
    client.post("/api/v1/auth/logout", headers=H, json={"push_endpoint": EP + "-out"})
    with SessionLocal() as db:
        assert db.scalar(select(PushSubscription).where(PushSubscription.endpoint_hash == push._hash(EP + "-out"))) is None
