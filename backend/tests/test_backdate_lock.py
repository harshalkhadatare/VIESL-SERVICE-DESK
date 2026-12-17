"""⏱ ERP back-date locks: working days (no Sundays), 10 AM reminders (employee 1 working day before; the department's
IT admins on the day and every working day after until 'Lock closed')."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models import BackdateLock, Notification, Ticket
from app.services import backdate_lock as bl
from tests.conftest import auth, make_ticket

API = "/api/v1/tickets"
IST = ZoneInfo("Asia/Kolkata")


def test_working_days_skip_sundays():
    wed = date(2026, 12, 16)                                    # a Wednesday
    assert bl.add_working_days(wed, 5) == date(2026, 12, 22)    # Thu Fri Sat (Sun) Mon Tue? → 17,18,19,21,22
    assert bl.add_working_days(date(2026, 12, 17), 5) == date(2026, 12, 23)   # the example: Wed 17 → Tue 23
    assert bl.add_working_days(date(2026, 12, 19), 1) == date(2026, 12, 21)   # Sat + 1 → Mon
    assert bl.previous_working_day(date(2026, 12, 21)) == date(2026, 12, 19)  # Mon → Sat
    assert bl.working_days_between(date(2026, 12, 19), date(2026, 12, 22)) == 2
    assert bl.working_days_between(date(2026, 12, 22), date(2026, 12, 19)) == -2


def _status(client, n, to, **extra):
    v = client.get(f"{API}/{n}", headers=auth("admin")).json()["version"]
    return client.post(f"{API}/{n}/status", headers=auth("admin"), json={"to_status": to, "expected_version": v, **extra})


def _resolve_with_lock(client, n, **lock):
    _status(client, n, "IN_PROGRESS")
    return _status(client, n, "RESOLVED", resolution_notes="Back-date lock opened for pending entries",
                   root_cause="Pending entries", resolution_type="erp_issue", **lock)


def test_open_lock_when_resolving_and_close_it(client):
    n = make_ticket(client, code="ERP_APP", subject="Open back date for Nov GRNs")["number"]
    r = _resolve_with_lock(client, n, lock_days=5, lock_approved_by="GM sir", lock_note="Approval 45/26")
    assert r.status_code == 200, r.text
    t = client.get(f"{API}/{n}", headers=auth("employee")).json()
    lock = t["backdate_lock"]
    today = datetime.now(IST).date()
    assert lock["open"] and lock["days"] == 5 and lock["approved_by"] == "GM sir"
    assert date.fromisoformat(lock["until"]) == bl.add_working_days(today, 5) and lock["days_left"] == 5
    assert date.fromisoformat(lock["until"]).weekday() != 6
    # the employee can see it but not close it
    assert client.post(f"{API}/{n}/backdate-lock/close", headers=auth("employee")).status_code == 403
    # dashboard list
    lst = client.get("/api/v1/dashboard/backdate-locks", headers=auth("admin")).json()["items"]
    assert any(x["number"] == n for x in lst)
    # change: an exact Sunday date moves to Monday
    nxt_sun = today + timedelta(days=(6 - today.weekday()) % 7 or 7)
    r = client.put(f"{API}/{n}/backdate-lock", headers=auth("admin"), json={"until": str(nxt_sun), "approved_by": "GM sir"})
    assert r.status_code == 200 and date.fromisoformat(r.json()["until"]) == nxt_sun + timedelta(days=1)
    assert r.json()["days"] is None
    # close → gone from the open list
    r = client.post(f"{API}/{n}/backdate-lock/close", headers=auth("admin"))
    assert r.status_code == 200 and r.json()["open"] is False
    assert all(x["number"] != n for x in client.get("/api/v1/dashboard/backdate-locks", headers=auth("admin")).json()["items"])
    assert client.post(f"{API}/{n}/backdate-lock/close", headers=auth("admin")).status_code == 422


def test_only_erp_tickets_and_only_it(client):
    n = make_ticket(client, code="ERP_APP", subject="IT desk ticket")["number"]
    with SessionLocal() as db:
        x = db.scalar(select(Ticket).where(Ticket.number == n)); x.desk = "it"; db.commit()
    r = _resolve_with_lock(client, n, lock_days=3)
    assert r.status_code == 422 and "ERP-IT" in r.text
    n2 = make_ticket(client, code="ERP_APP", subject="Bad dates")["number"]
    assert client.put(f"{API}/{n2}/backdate-lock", headers=auth("admin"), json={"until": str(date(2020, 1, 1))}).status_code == 422
    assert client.put(f"{API}/{n2}/backdate-lock", headers=auth("admin"), json={"days": 0}).status_code == 422
    assert client.put(f"{API}/{n2}/backdate-lock", headers=auth("admin"), json={}).status_code == 422
    # without a lock, resolving works exactly as before
    assert _resolve_with_lock(client, n2).status_code == 200
    assert client.get(f"{API}/{n2}", headers=auth("admin")).json()["backdate_lock"] is None


def _at(d: date, hh=10, mm=5):
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST)


def _notes(db, lock_id_ticket, event):
    return db.scalars(select(Notification).where(Notification.ticket_id == lock_id_ticket, Notification.event == event)).all()


def test_reminders_at_10am(client):
    from app.services.staff import desk_staff_ids
    n = make_ticket(client, code="ERP_APP", subject="Reminder flow")["number"]
    assert _resolve_with_lock(client, n, lock_days=2, lock_approved_by="GM sir").status_code == 200
    with SessionLocal() as db:
        t = db.scalar(select(Ticket).where(Ticket.number == n))
        lock = db.scalar(select(BackdateLock).where(BackdateLock.ticket_id == t.id))
        until = date(2026, 12, 22)            # a Tuesday deadline
        lock.until = until; db.commit()
        tid, requester = t.id, t.requester_id
        admins = set(desk_staff_ids(db, "erp"))
        mon = date(2026, 12, 21)
        # 09:30 on the day before → nothing yet
        assert bl.run_lock_reminders(db, _at(mon, 9, 30)) == {"user": 0, "admin": 0}
        # 10:05 on Monday (one working day before) → the employee only
        assert bl.run_lock_reminders(db, _at(mon))["user"] == 1
        assert {x.user_id for x in _notes(db, tid, "backdate_lock_ending")} == {requester}
        assert not _notes(db, tid, "backdate_lock_due")
        assert bl.run_lock_reminders(db, _at(mon, 15))["user"] == 0           # only once
        # Tuesday 10:05 → all ERP-IT admins, never the employee
        r = bl.run_lock_reminders(db, _at(until))
        assert r["admin"] == len(admins) and r["user"] == 0
        assert {x.user_id for x in _notes(db, tid, "backdate_lock_due")} == admins
        assert bl.run_lock_reminders(db, _at(until, 16))["admin"] == 0         # once a day
        # Wednesday → again; Sunday → nothing
        assert bl.run_lock_reminders(db, _at(date(2026, 12, 23)))["admin"] == len(admins)
        assert bl.run_lock_reminders(db, _at(date(2026, 12, 27)))["admin"] == 0
        assert bl.run_lock_reminders(db, _at(date(2026, 12, 28)))["admin"] == len(admins)
        assert len({x.user_id for x in _notes(db, tid, "backdate_lock_ending")}) == 1   # employee told once in total
    # "Lock closed" stops them
    client.post(f"{API}/{n}/backdate-lock/close", headers=auth("admin"))
    with SessionLocal() as db:
        assert bl.run_lock_reminders(db, _at(date(2026, 12, 29)))["admin"] == 0
