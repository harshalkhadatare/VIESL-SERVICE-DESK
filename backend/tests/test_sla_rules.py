"""SLA rules: Pending Employee / Vendor / Approval hold the clock; only office time (Mon–Sat 9:30–18:30 IST) counts."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models import BusinessCalendar, SLATracking, Ticket, TicketStatus
from app.services.business_time import add_business_minutes, business_minutes_between
from app.services.scheduler import run_sla_checks
from app.services.sla import spec_for
from tests.conftest import SessionLocal, auth, make_ticket

API = "/api/v1/tickets"
IST = ZoneInfo("Asia/Kolkata")


def test_pending_statuses_hold_the_clock():
    with SessionLocal() as db:
        holds = {s.code for s in db.scalars(select(TicketStatus).where(TicketStatus.pauses_sla.is_(True)))}
    assert {"PENDING_EMPLOYEE", "PENDING_VENDOR", "PENDING_APPROVAL", "PENDING_CHANGE"} <= holds
    assert not {"SUBMITTED", "ASSIGNED", "IN_PROGRESS"} & holds
    with SessionLocal() as db:
        assert db.scalar(select(TicketStatus.name).where(TicketStatus.code == "PENDING_CHANGE")) == "Pending"


def test_office_hours_monday_to_saturday_930_to_1830():
    with SessionLocal() as db:
        cal = db.scalar(select(BusinessCalendar).where(BusinessCalendar.is_default.is_(True)))
        assert (cal.working_days, cal.work_start.strftime("%H:%M"), cal.work_end.strftime("%H:%M"),
                cal.timezone) == ("1111110", "09:30", "18:30", "Asia/Kolkata")
        spec = spec_for(db, cal.id)
    at = lambda *a: datetime(*a, tzinfo=IST)   # noqa: E731
    # a full working day is 9 hours; Saturday counts; Sunday doesn't
    assert business_minutes_between(at(2026, 12, 7, 9, 30), at(2026, 12, 7, 18, 30), spec) == 540    # Monday
    assert business_minutes_between(at(2026, 12, 12, 9, 30), at(2026, 12, 12, 18, 30), spec) == 540  # Saturday
    assert business_minutes_between(at(2026, 12, 13, 0, 0), at(2026, 12, 13, 23, 59), spec) == 0     # Sunday
    # before 9:30 / after 18:30 doesn't count: 8:00 → 10:00 is 30 minutes, 18:00 → 21:00 is 30 minutes
    assert business_minutes_between(at(2026, 12, 8, 8, 0), at(2026, 12, 8, 10, 0), spec) == 30
    assert business_minutes_between(at(2026, 12, 8, 18, 0), at(2026, 12, 8, 21, 0), spec) == 30
    # raised Saturday 6 PM with 1 hour left → due Monday 10:00 (Sunday skipped)
    assert add_business_minutes(at(2026, 12, 12, 18, 0), 60, spec) == at(2026, 12, 14, 10, 0)
    # raised at night → clock starts at 9:30 next morning
    assert add_business_minutes(at(2026, 12, 8, 22, 0), 60, spec) == at(2026, 12, 9, 10, 30)


def test_pending_vendor_holds_and_resumes(client):
    t = make_ticket(client, code="ERP_APP", impact=2, urgency=2)
    n = t["number"]
    d = client.post(f"{API}/{n}/status", headers=auth("admin"), json={
        "to_status": "IN_PROGRESS", "expected_version": t["version"]}).json()
    d = client.post(f"{API}/{n}/status", headers=auth("admin"), json={
        "to_status": "PENDING_VENDOR", "reason": "Waiting for Dell part", "expected_version": d["version"]}).json()
    assert d["sla"]["is_paused"] is True and d["sla"]["state"] == "paused"
    with SessionLocal() as db:
        tid = db.scalar(select(Ticket.id).where(Ticket.number == n))
        s = db.get(SLATracking, tid)
        due = s.resolution_due_at
        # pretend the vendor has taken 3 days so far, past the deadline: a held ticket is never flagged overdue
        s.paused_at = s.paused_at - timedelta(days=3)
        s.resolution_due_at = s.paused_at
        db.commit()
        run_sla_checks(db)
        assert not db.get(SLATracking, tid).resolution_breached
    client.post(f"{API}/{n}/status", headers=auth("admin"), json={
        "to_status": "IN_PROGRESS", "expected_version": d["version"]})
    with SessionLocal() as db:
        s = db.get(SLATracking, tid)
        assert s.paused_at is None and s.paused_minutes >= 9 * 60   # at least one full office day held
        assert s.resolution_due_at > due                           # deadline pushed out by the held time


def test_pending_approval_holds_too(client):
    t = make_ticket(client, code="ERP_APP", impact=2, urgency=2)
    d = client.post(f"{API}/{t['number']}/status", headers=auth("admin"), json={
        "to_status": "IN_PROGRESS", "expected_version": t["version"]}).json()
    d = client.post(f"{API}/{t['number']}/status", headers=auth("admin"), json={
        "to_status": "PENDING_APPROVAL", "reason": "Manager approval", "expected_version": d["version"]}).json()
    assert d["sla"]["is_paused"] is True


def test_pending_holds_too(client):
    t = make_ticket(client, code="ERP_APP", impact=2, urgency=2)
    d = client.post(f"{API}/{t['number']}/status", headers=auth("admin"), json={
        "to_status": "IN_PROGRESS", "expected_version": t["version"]}).json()
    d = client.post(f"{API}/{t['number']}/status", headers=auth("admin"), json={
        "to_status": "PENDING_CHANGE", "reason": "Waiting for the change window", "expected_version": d["version"]})
    assert d.status_code == 200, d.text
    d = d.json()
    assert d["status"]["name"] == "Pending" and d["sla"]["is_paused"] is True
