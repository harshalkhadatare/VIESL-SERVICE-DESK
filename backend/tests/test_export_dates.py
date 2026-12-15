"""Excel export: choose dates (raised or resolved); everyone can download their OWN tickets."""
import io
from datetime import date, datetime, timedelta, timezone

import openpyxl
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models import Ticket
from tests.conftest import auth, make_ticket

X = "/api/v1/tickets/export.xlsx"


def _numbers(content: bytes) -> set[str]:
    wb = openpyxl.load_workbook(io.BytesIO(content))
    out = set()
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for v in row:
                if isinstance(v, str) and (v.startswith("IT-") or v.startswith("ERP-")) and len(v) <= 16:
                    out.add(v)
    return out


def _backdate(number: str, days: int, resolved_days: int | None = None):
    with SessionLocal() as db:
        t = db.scalar(select(Ticket).where(Ticket.number == number))
        t.created_at = datetime.now(timezone.utc) - timedelta(days=days)
        if resolved_days is not None:
            t.status_code, t.resolved_at = "RESOLVED", datetime.now(timezone.utc) - timedelta(days=resolved_days)
        db.commit()


def test_dates_pick_exactly_the_right_tickets(client):
    # employee2's tickets, so other tests' counts for "employee" are not affected by the back-dating
    old = make_ticket(client, role="employee2", subject="Old one")["number"]
    mid = make_ticket(client, role="employee2", subject="Mid one")["number"]
    new = make_ticket(client, role="employee2", subject="New one")["number"]
    _backdate(old, 40)
    _backdate(mid, 10, resolved_days=2)
    today, d15 = date.today(), date.today() - timedelta(days=15)
    r = client.get(X, params={"scope": "all", "date_from": str(d15), "date_to": str(today)}, headers=auth("admin"))
    assert r.status_code == 200
    got = _numbers(r.content)
    assert mid in got and new in got and old not in got
    # by resolved date: only the ticket resolved 2 days ago
    r = client.get(X, params={"scope": "all", "resolved_from": str(today - timedelta(days=3)), "resolved_to": str(today)},
                   headers=auth("admin"))
    got = _numbers(r.content)
    assert mid in got and new not in got and old not in got


def test_everyone_can_download_their_own_tickets_only(client):
    mine = make_ticket(client, subject="Mine only")["number"]
    other = make_ticket(client, role="employee2", subject="Not mine")["number"]
    r = client.get(X, params={"scope": "all", "date_from": str(date.today()), "date_to": str(date.today())},
                   headers=auth("employee"))
    assert r.status_code == 200 and "My_tickets" in r.headers["content-disposition"]
    got = _numbers(r.content)
    assert mine in got and other not in got
    # even asking for someone else's employee ID gives only your own
    r = client.get(X, params={"requester": "id:1"}, headers=auth("employee"))
    assert other not in _numbers(r.content)
