"""One meaning of "resolved" everywhere: resolved, or closed without a resolution (e.g. closed automatically
after no reply). Home trend, dashboards and the ticket list all agree."""
from datetime import date, timedelta

from app.core.database import SessionLocal
from app.models import Ticket
from app.models.base import utcnow
from tests.conftest import auth, make_ticket


def test_closed_without_resolution_counts_as_resolved_everywhere(client):
    a = make_ticket(client, subject="Resolved the normal way")
    b = make_ticket(client, subject="Closed after no reply")
    c = make_ticket(client, subject="Cancelled is not resolved")
    with SessionLocal() as db:
        now = utcnow()
        ta, tb, tc = (db.query(Ticket).filter_by(number=x["number"]).one() for x in (a, b, c))
        ta.status_code, ta.resolved_at = "RESOLVED", now                       # resolved the normal way
        # what the no-reply auto-close does: CLOSED with no resolved time
        tb.status_code, tb.closed_at, tb.closure_reason, tb.resolved_at = "CLOSED", now, "no_response", None
        tc.status_code, tc.closed_at, tc.closure_reason = "CANCELLED", now, "cancelled"
        db.commit()

    tr = client.get("/api/v1/dashboard/my-trend", params={"period": "6m"}, headers=auth("employee")).json()
    start = tr["points"][0]["date"]
    lst = client.get("/api/v1/tickets", params={"scope": "mine", "resolved_from": start, "page_size": 100},
                     headers=auth("employee")).json()
    got = {x["number"] for x in lst["items"]}
    assert {a["number"], b["number"]} <= got and c["number"] not in got
    assert tr["totals"]["resolved"] == lst["total"]          # the tile and the list it opens agree
    raised = client.get("/api/v1/tickets", params={"scope": "mine", "date_from": start, "page_size": 100},
                        headers=auth("employee")).json()
    assert tr["totals"]["raised"] == raised["total"]
    # admin dashboard "resolved today" includes both too, and matches its list
    today = client.get("/api/v1/dashboard/ops", headers=auth("admin")).json()["today"]
    tl = client.get("/api/v1/tickets", params={"today": "resolved", "page_size": 100}, headers=auth("admin")).json()
    assert today["resolved"] == tl["total"] and {a["number"], b["number"]} <= {x["number"] for x in tl["items"]}
    assert client.get("/api/v1/tickets", params={"resolved_from": str(date.today() + timedelta(days=2))},
                      headers=auth("admin")).json()["total"] == 0
