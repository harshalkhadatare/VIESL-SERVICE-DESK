"""Email notifications: queued per notification, sent right after the request, retried on failure,
never sent to demo / reserved addresses, and showing the assigned person."""
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.models import Notification, Role, Ticket, User, UserRole
from app.services import notifications as notif
from app.services.notifications import EmailProvider, deliver_pending_emails, set_email_provider
from tests.conftest import SessionLocal, auth, category_id


class FakeProvider(EmailProvider):
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, to, subject, text, html_body=None, images=None):
        if self.fail:
            raise ConnectionRefusedError("relay down")
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html_body, "images": images or {}})


@pytest.fixture
def mail(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "email_enabled", True)
    monkeypatch.setattr(s, "smtp_host", "smtp.office365.com")
    monkeypatch.setattr(s, "app_base_url", "https://servicedesk.vision.test")
    p = FakeProvider()
    set_email_provider(p)
    yield p
    set_email_provider(None)


def _real_user(email, name, role_code):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        if not u:
            u = User(employee_code=email[:20], email=email, full_name=name, password_hash=hash_password("X"),
                     department_id=None, is_demo=False)
            db.add(u)
            db.flush()
            db.add(UserRole(user_id=u.id, role_id=db.scalar(select(Role.id).where(Role.code == role_code))))
            db.commit()
        return u.id


def _hdr(uid):
    return {"Authorization": "Bearer " + create_access_token(uid)[0]}


def test_emails_sent_with_assignee_name(client, mail):
    emp = _real_user("ravi.employee@visioninfra.co.in", "Ravi Employee", "employee")
    adm = _real_user("kiran.admin@visioninfra.co.in", "Kiran Admin", "it_admin")
    r = client.post("/api/v1/tickets", headers=_hdr(emp), json={
        "subject": "Email flow printer", "description": "Printer not working at all", "category_id": category_id("QUERY")})
    t = r.json()
    assert any(m["to"] == "ravi.employee@visioninfra.co.in" and t["number"] in m["subject"] for m in mail.sent)
    mail.sent.clear()
    r = client.post(f"/api/v1/tickets/{t['number']}/assign", headers=auth("admin"),
                    json={"assignee_id": adm, "expected_version": t["version"]})
    assert r.status_code == 200
    to_admin = [m for m in mail.sent if m["to"] == "kiran.admin@visioninfra.co.in"]
    to_emp = [m for m in mail.sent if m["to"] == "ravi.employee@visioninfra.co.in"]
    assert to_admin and "assigned to you" in to_admin[0]["subject"]
    assert to_emp and "Kiran Admin" in to_emp[0]["subject"]
    assert "Assigned to:    Kiran Admin (" in to_emp[0]["text"] and "Kiran Admin" in to_emp[0]["html"]
    assert f"https://servicedesk.vision.test/#/tickets/{t['number']}" in to_emp[0]["text"]
    with SessionLocal() as db:
        tid = db.scalar(select(Ticket.id).where(Ticket.number == t["number"]))
        statuses = {n.email_status for n in db.scalars(select(Notification).where(Notification.ticket_id == tid))
                    if n.user_id in (emp, adm)}
    assert statuses == {"sent"}


def test_demo_addresses_never_emailed(client, mail):
    r = client.post("/api/v1/tickets", headers=auth("employee"), json={
        "subject": "Demo user email skip", "description": "Should not send email", "category_id": category_id("QUERY")})
    assert not [m for m in mail.sent if m["to"].endswith("example.com")]
    with SessionLocal() as db:
        tid = db.scalar(select(Ticket.id).where(Ticket.number == r.json()["number"]))
        demo = {n.email_status for n in db.scalars(select(Notification).join(User, User.id == Notification.user_id)
                                                  .where(Notification.ticket_id == tid, User.is_demo.is_(True)))}
        assert demo == {"skipped"}


def test_failed_email_is_retried_later(client, mail):
    emp = _real_user("retry.employee@visioninfra.co.in", "Retry Employee", "employee")
    set_email_provider(FakeProvider(fail=True))
    client.post("/api/v1/tickets", headers=_hdr(emp), json={
        "subject": "Retry email case", "description": "Relay is down right now", "category_id": category_id("QUERY")})
    with SessionLocal() as db:
        n = db.scalar(select(Notification).where(Notification.user_id == emp).order_by(Notification.id.desc()))
        assert n.email_status == "pending" and n.email_attempts == 1 and "relay down" in n.email_last_error
        set_email_provider(mail)
        assert deliver_pending_emails(db) >= 1
        db.refresh(n)
        assert n.email_status == "sent"


def test_no_email_when_disabled(client):
    assert not notif.email_configured()
    r = client.post("/api/v1/tickets", headers=auth("employee"), json={
        "subject": "Email disabled case", "description": "No email expected here", "category_id": category_id("QUERY")})
    with SessionLocal() as db:
        tid = db.scalar(select(Ticket.id).where(Ticket.number == r.json()["number"]))
        assert {n.email_status for n in db.scalars(select(Notification).where(Notification.ticket_id == tid))} == {"none"}


def test_admin_email_status_and_test_send(client, mail):
    s = client.get("/api/v1/admin/email", headers=auth("admin")).json()
    assert s["enabled"] and s["configured"] and s["smtp_host"] == "smtp.office365.com"
    r = client.post("/api/v1/admin/email/test", headers=auth("admin"), json={"to": "it.head@visioninfra.co.in"})
    assert r.status_code == 200 and mail.sent[-1]["to"] == "it.head@visioninfra.co.in"
    assert client.post("/api/v1/admin/email/test", headers=auth("employee"), json={}).status_code == 403


def test_test_email_reports_smtp_error(client, mail):
    set_email_provider(FakeProvider(fail=True))
    r = client.post("/api/v1/admin/email/test", headers=auth("admin"), json={"to": "it.head@visioninfra.co.in"})
    assert r.status_code == 422 and "relay down" in r.json()["error"]["message"]


def test_test_email_when_not_configured(client):
    r = client.post("/api/v1/admin/email/test", headers=auth("admin"), json={})
    assert r.status_code == 422 and "not configured" in r.json()["error"]["message"]


# ---------------------------------------------------------------- department routing, requester updates, design
def _set_desk(uid, desk):
    with SessionLocal() as db:
        db.get(User, uid).desk = desk
        db.commit()


def test_new_ticket_emails_only_that_departments_admins(client, mail):
    emp = _real_user("desk.employee@visioninfra.co.in", "Desk Employee", "employee")
    it_adm = _real_user("it.only@visioninfra.co.in", "It Only", "it_admin")
    erp_adm = _real_user("erp.only@visioninfra.co.in", "Erp Only", "it_admin")
    _set_desk(it_adm, "it")
    _set_desk(erp_adm, "erp")

    def new(code, desk):
        mail.sent.clear()
        client.post("/api/v1/tickets", headers=_hdr(emp), json={"subject": f"Routing {desk}", "description": "routing test text",
                                                                "category_id": category_id(code), "desk": desk})
        return {m["to"] for m in mail.sent}
    got = new("PRINTER", "it")
    assert "it.only@visioninfra.co.in" in got and "erp.only@visioninfra.co.in" not in got
    got = new("ERP_APP", "erp")
    assert "erp.only@visioninfra.co.in" in got and "it.only@visioninfra.co.in" not in got
    got = new("ERP_APP", "both")
    assert {"erp.only@visioninfra.co.in", "it.only@visioninfra.co.in"} <= got
    assert "desk.employee@visioninfra.co.in" in got        # the employee's own "we received it" email


def test_every_it_action_emails_the_employee_but_not_delete(client, mail):
    emp = _real_user("steps.employee@visioninfra.co.in", "Steps Employee", "employee")
    r = client.post("/api/v1/tickets", headers=_hdr(emp), json={"subject": "Lifecycle mails", "description": "lifecycle test",
                                                                 "category_id": category_id("HARDWARE"), "desk": "it"})
    n = r.json()["number"]

    def to_emp():
        return [m for m in mail.sent if m["to"] == "steps.employee@visioninfra.co.in"]
    mail.sent.clear()
    v = client.get(f"/api/v1/tickets/{n}", headers=auth("admin")).json()["version"]
    v = client.post(f"/api/v1/tickets/{n}/priority", headers=auth("admin"),
                    json={"impact": 1, "urgency": 1, "reason": "CEO laptop", "expected_version": v}).json()["version"]
    assert to_emp() and "priority" in to_emp()[-1]["subject"].lower()
    mail.sent.clear()
    v = client.post(f"/api/v1/tickets/{n}/status", headers=auth("admin"),
                    json={"to_status": "IN_PROGRESS", "expected_version": v}).json()["version"]
    assert to_emp()
    mail.sent.clear()
    v = client.post(f"/api/v1/tickets/{n}/status", headers=auth("admin"),
                    json={"to_status": "PENDING_VENDOR", "reason": "Part ordered", "expected_version": v}).json()["version"]
    assert to_emp() and "Part ordered" in to_emp()[-1]["text"]
    mail.sent.clear()
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "Part arrives Monday"})
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "secret", "is_internal": True})
    assert len(to_emp()) == 1 and "Part arrives Monday" in to_emp()[0]["text"]
    mail.sent.clear()
    v = client.get(f"/api/v1/tickets/{n}", headers=auth("admin")).json()["version"]
    v = client.post(f"/api/v1/tickets/{n}/status", headers=auth("admin"),
                    json={"to_status": "IN_PROGRESS", "expected_version": v}).json()["version"]
    client.post(f"/api/v1/tickets/{n}/status", headers=auth("admin"),
                json={"to_status": "RESOLVED", "resolution_type": "erp_issue", "root_cause": "Loose cable", "resolution_notes": "Replaced the keyboard", "expected_version": v})
    resolved = [m for m in to_emp() if "resolved" in m["subject"].lower()]
    assert resolved and "fixed" in resolved[0]["html"] and "sd-resolved" in resolved[0]["images"]
    assert resolved[0]["images"]["sd-resolved"][:6] == b"GIF89a"
    mail.sent.clear()
    assert client.delete(f"/api/v1/tickets/{n}", headers=auth("admin")).status_code == 204
    assert not to_emp()                                            # deleted tickets are never emailed


def test_email_message_has_inline_animation():
    from app.services.notifications import build_message
    from app.services.email_template import art
    msg = build_message("a@b.c", "Subj", "plain", "<img src='cid:sd-received'>", {"sd-received": art("received")})
    raw = msg.as_string()
    assert "multipart/alternative" in raw and "multipart/related" in raw and "Content-ID: <sd-received>" in raw
    assert msg["Auto-Submitted"] == "auto-generated"


def test_chat_messages_reach_all_desk_admins_and_the_employee(client, mail, monkeypatch):
    """Employee writes → the assigned admin AND every admin of that desk get bell + email + phone.
    Admin replies → the employee gets bell + email + phone (and the assigned admin, if someone else replied)."""
    from app.services import push
    phones = []
    monkeypatch.setattr(push, "_sender", lambda sub, data: (phones.append((sub.user_id, data["title"])), 201)[1])
    emp = _real_user("chat.employee@visioninfra.co.in", "Chat Employee", "employee")
    a1 = _real_user("chat.admin1@visioninfra.co.in", "Chat AdminOne", "it_admin")
    a2 = _real_user("chat.admin2@visioninfra.co.in", "Chat AdminTwo", "it_admin")
    erp = _real_user("chat.erp@visioninfra.co.in", "Chat Erp", "it_admin")
    _set_desk(a1, "it"); _set_desk(a2, "it"); _set_desk(erp, "erp")
    keys = {"p256dh": "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM",
            "auth": "tBHItJI5svbpez7KI4CCXg"}
    for uid in (emp, a1, a2):
        client.post("/api/v1/push/subscribe", headers=_hdr(uid), json={"endpoint": f"https://push.example/{uid}", "keys": keys})
    n = client.post("/api/v1/tickets", headers=_hdr(emp), json={"subject": "Chat mails", "description": "chat test text",
                                                                 "category_id": category_id("HARDWARE"), "desk": "it"}).json()["number"]
    with SessionLocal() as db:   # assigned to admin one
        t = db.scalar(select(Ticket).where(Ticket.number == n))
        t.assignee_id = a1
        db.commit()

    # the employee writes in the chat
    mail.sent.clear(); phones.clear()
    client.post(f"/api/v1/tickets/{n}/comments", headers=_hdr(emp), json={"body": "Screen still flickering"})
    to = {m["to"] for m in mail.sent}
    assert {"chat.admin1@visioninfra.co.in", "chat.admin2@visioninfra.co.in"} <= to    # assigned + other IT admin
    assert "chat.erp@visioninfra.co.in" not in to                                      # not the ERP-IT team
    assert "chat.employee@visioninfra.co.in" not in to                                 # not the writer
    assert {a1, a2} <= {u for u, _ in phones} and emp not in {u for u, _ in phones}
    assert any("Screen still flickering" in m["text"] for m in mail.sent)

    # admin two answers (not the assigned one)
    mail.sent.clear(); phones.clear()
    client.post(f"/api/v1/tickets/{n}/comments", headers=_hdr(a2), json={"body": "Please restart the laptop"})
    to = {m["to"] for m in mail.sent}
    assert "chat.employee@visioninfra.co.in" in to and "chat.admin1@visioninfra.co.in" in to
    assert "chat.admin2@visioninfra.co.in" not in to
    assert {emp, a1} <= {u for u, _ in phones}
    assert any(t.startswith("New reply on") for u, t in phones if u == emp)
