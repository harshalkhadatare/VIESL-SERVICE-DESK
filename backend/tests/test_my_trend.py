"""Employee home: my own ticket trend."""
from datetime import timedelta

from sqlalchemy import select

from app.models import Ticket, utcnow
from tests.conftest import SessionLocal, auth, make_ticket


def test_my_trend_counts_only_my_tickets(client):
    mine = [make_ticket(client, subject=f"Mine {i}")["number"] for i in range(3)]

    with SessionLocal() as db:   # one of mine was raised 40 days ago and resolved 2 days later
        t = db.scalar(select(Ticket).where(Ticket.number == mine[0]))
        t.created_at = utcnow() - timedelta(days=40)
        t.resolved_at = t.created_at + timedelta(days=2)
        t.status_code = "RESOLVED"
        db.commit()
    for period, n, bucket in (("30d", 30, "day"), ("6m", 26, "week"), ("12m", 12, "month")):
        r = client.get("/api/v1/dashboard/my-trend", params={"period": period}, headers=auth("employee"))
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["bucket"] == bucket and len(d["points"]) == n and all("label" in x for x in d["points"])
    d30 = client.get("/api/v1/dashboard/my-trend", params={"period": "30d"}, headers=auth("employee")).json()
    d6 = client.get("/api/v1/dashboard/my-trend", params={"period": "6m"}, headers=auth("employee")).json()
    assert d6["totals"]["raised"] == d30["totals"]["raised"] + 1          # the 40-day-old one only in 6 months
    assert d6["totals"]["resolved"] >= 1 and d6["totals"]["avg_resolution_hours"] is not None
    assert len(d6["by_category"]) <= 6 and sum(x["value"] for x in d6["by_category"]) <= d6["totals"]["raised"]   # top 6 only
    assert {s["label"] for s in d6["by_status"]} == {"Waiting for you", "Being worked on", "Resolved", "Closed", "Cancelled"}
    # someone else's view doesn't include these tickets
    other_view = client.get("/api/v1/dashboard/my-trend", params={"period": "6m"}, headers=auth("admin")).json()
    assert other_view["totals"]["raised"] != d6["totals"]["raised"] or d6["totals"]["raised"] == 0
    assert client.get("/api/v1/dashboard/my-trend", params={"period": "5y"}, headers=auth("employee")).status_code == 422
