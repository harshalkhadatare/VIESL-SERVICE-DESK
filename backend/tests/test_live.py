"""Live updates: /live stamps change when something the person can see changes — and only then."""
from tests.conftest import auth, make_ticket
from tests.test_email_notifications import _hdr, _real_user
from tests.test_tasks_v3 import _setup

LIVE = "/api/v1/live"


def _stamp(client, who, **q):
    r = client.get(LIVE, params=q, headers=who if isinstance(who, dict) else auth(who))
    assert r.status_code == 200, r.text
    return r.json()


def test_ticket_stamp_follows_visible_changes_only(client):
    t = make_ticket(client)
    n = t["number"]
    s0 = _stamp(client, "employee", ticket=n)["ticket"]
    assert s0 and _stamp(client, "employee", ticket=n)["ticket"] == s0   # nothing changed → same stamp
    # an internal note: the employee's stamp must not move (not even a hint); IT's does
    it0 = _stamp(client, "admin", ticket=n)["ticket"]
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "secret", "is_internal": True})
    assert _stamp(client, "employee", ticket=n)["ticket"] == s0
    assert _stamp(client, "admin", ticket=n)["ticket"] != it0
    # a public reply moves it
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "Working on it"})
    s1 = _stamp(client, "employee", ticket=n)["ticket"]
    assert s1 != s0
    # a status change moves it
    client.post(f"/api/v1/tickets/{n}/status", headers=auth("admin"), json={
        "to_status": "IN_PROGRESS", "expected_version": client.get(f"/api/v1/tickets/{n}", headers=auth("admin")).json()["version"]})
    s2 = _stamp(client, "employee", ticket=n)["ticket"]
    assert s2 != s1
    # a file moves it
    client.post(f"/api/v1/tickets/{n}/attachments", headers=auth("employee"),
                files={"file": ("a.pdf", b"%PDF-1.4 x", "application/pdf")})
    assert _stamp(client, "employee", ticket=n)["ticket"] != s2
    # someone who can't see the ticket gets nothing
    _real_user("live.other@visioninfra.co.in", "Other Person", "employee")
    assert _stamp(client, _hdr_email("live.other@visioninfra.co.in"), ticket=n)["ticket"] is None


def _hdr_email(email):
    from sqlalchemy import select

    from app.models import User
    from tests.conftest import SessionLocal
    with SessionLocal() as db:
        return _hdr(db.scalar(select(User.id).where(User.email == email)))


def test_lists_stamp_and_unread(client):
    before = _stamp(client, "admin", tickets=1)
    make_ticket(client, subject="Live list check")
    after = _stamp(client, "admin", tickets=1)
    assert after["tickets"] != before["tickets"]                 # a new ticket shows up in the list
    assert after["unread"]["desk"] >= before["unread"]["desk"]   # and the bell count comes along
    assert set(after["unread"]) == {"desk", "tasks"}
    assert "ticket" not in after and "task" not in after          # only what was asked for


def test_task_stamp(client):
    mgr, emp, n = _setup(client, "live")
    s0 = _stamp(client, _hdr(mgr), task=n, tasks=1)
    client.post(f"/api/v1/tasks/{n}/updates", json={"body": "On my way"}, headers=_hdr(emp))
    s1 = _stamp(client, _hdr(mgr), task=n, tasks=1)
    assert s1["task"] != s0["task"] and s1["tasks"] != s0["tasks"]
    assert s1["unread"]["tasks"] >= 1                             # the assigner was notified
    # someone not on the task can't watch it
    outsider = _real_user("live.out@visioninfra.co.in", "Out Sider", "manager_l2")
    assert _stamp(client, _hdr(outsider), task=n)["task"] is None
