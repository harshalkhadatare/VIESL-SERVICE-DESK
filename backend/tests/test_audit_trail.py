"""audit_trail: a readable row (who, date, time, action) for everything done to tickets and tasks."""
import json

from sqlalchemy import select

from app.models import AuditTrail
from tests.conftest import SessionLocal, auth, make_ticket
from tests.test_email_notifications import _hdr
from tests.test_tasks_v3 import _setup

API = "/api/v1/tickets"


def _rows(number):
    with SessionLocal() as db:
        return db.scalars(select(AuditTrail).where(AuditTrail.record_number == number).order_by(AuditTrail.id)).all()


def test_ticket_life_is_recorded_and_kept_after_delete(client):
    t = make_ticket(client, subject="Laptop screen flickers")
    n = t["number"]
    client.post(f"{API}/{n}/comments", headers=auth("employee"), json={"body": "It started after the update"})
    client.post(f"{API}/{n}/comments", headers=auth("admin"), json={"body": "check driver", "is_internal": True})
    v = client.get(f"{API}/{n}", headers=auth("admin")).json()["version"]
    v = client.post(f"{API}/{n}/status", headers=auth("admin"),
                    json={"to_status": "IN_PROGRESS", "expected_version": v}).json()["version"]
    client.post(f"{API}/{n}/status", headers=auth("admin"),
                json={"to_status": "PENDING_VENDOR", "reason": "Waiting for Dell", "expected_version": v})
    client.post(f"{API}/{n}/attachments", headers=auth("employee"), files={"file": ("photo.jpg", b"\xff\xd8\xff\xe0" + b"0" * 40, "image/jpeg")})
    assert client.delete(f"{API}/{n}", headers=auth("admin")).status_code == 204

    rows = _rows(n)
    actions = [r.action for r in rows]
    for a in ("Created", "Reply added", "Internal note added", "Status changed", "Attachment added", "Deleted"):
        assert a in actions, (a, actions)
    first, last = rows[0], rows[-1]
    assert first.action == "Created" and first.created_by_name and first.created_by_employee_id
    assert first.action_date and first.action_time and first.record_title == "Laptop screen flickers"
    vendor = next(r for r in rows if r.details and "Pending Vendor" in r.details)
    assert "In Progress → Pending Vendor" in vendor.details and "Reason: Waiting for Dell" in vendor.details
    # the delete row says who deleted it and keeps everything the ticket held
    assert last.action == "Deleted" and last.done_by_employee_id and last.done_by_name != "System"
    snap = json.loads(last.snapshot)
    assert snap["subject"] == "Laptop screen flickers" and snap["description"]
    assert [m["text"] for m in snap["messages"]] == ["It started after the update", "check driver"]
    assert snap["files"][0]["name"] == "photo.jpg" and snap["status"] == "Pending Vendor"


def test_task_life_is_recorded(client):
    mgr, emp, n = _setup(client, "trail")
    client.post(f"/api/v1/tasks/{n}/updates", json={"progress": 40, "body": "Counted half"}, headers=_hdr(emp))
    rows = _rows(n)
    acts = [r.action for r in rows]
    assert acts[0] == "Created" and "Progress updated" in acts
    prog = next(r for r in rows if r.action == "Progress updated")
    assert "40% done" in prog.details and "Counted half" in prog.details
    assert all(r.record_type == "Task" and r.created_by_name for r in rows)
