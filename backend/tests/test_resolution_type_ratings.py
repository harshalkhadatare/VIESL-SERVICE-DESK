"""ERP-IT resolution type (ERP Issue / Deletion / Master Data) and the dashboard's Satisfaction drill-down."""
from tests.conftest import auth, make_ticket

API = "/api/v1/tickets"


def _resolve(client, n, **body):
    v = client.get(f"{API}/{n}", headers=auth("admin")).json()["version"]
    return client.post(f"{API}/{n}/status", headers=auth("admin"),
                       json={"to_status": "RESOLVED", "root_cause": "Wrong entry", "expected_version": v, **body})


def _work(client, n):
    v = client.get(f"{API}/{n}", headers=auth("admin")).json()["version"]
    client.post(f"{API}/{n}/status", headers=auth("admin"), json={"to_status": "IN_PROGRESS", "expected_version": v})


def test_erp_ticket_needs_a_resolution_type(client):
    n = make_ticket(client, code="ERP_APP", subject="GRN not posting")["number"]
    _work(client, n)
    r = _resolve(client, n, resolution_notes="Fixed the posting rule")
    assert r.status_code == 422 and "resolution type" in r.text.lower()
    assert _resolve(client, n, resolution_notes="Fixed the posting rule", resolution_type="bogus").status_code == 422
    r = _resolve(client, n, resolution_notes="Deleted the duplicate GRN", resolution_type="deletion")
    assert r.status_code == 200, r.text
    t = client.get(f"{API}/{n}", headers=auth("employee")).json()
    assert t["resolution_type"] == "deletion" and t["resolution_notes"] == "Deleted the duplicate GRN"


def test_master_data_needs_no_resolution_note(client):
    n = make_ticket(client, code="ERP_APP", subject="New item code")["number"]
    _work(client, n)
    r = _resolve(client, n, resolution_type="master_data")
    assert r.status_code == 200, r.text
    t = client.get(f"{API}/{n}", headers=auth("admin")).json()
    assert t["resolution_type"] == "master_data" and t["resolution_notes"] == "Master data updated."
    n2 = make_ticket(client, code="ERP_APP", subject="Another master change")["number"]
    _work(client, n2)
    assert _resolve(client, n2, resolution_type="erp_issue").status_code == 422          # others still need a note


def test_it_tickets_are_unchanged(client):
    n = make_ticket(client, code="ERP_APP", subject="Cable came loose")["number"]
    from app.core.database import SessionLocal
    from app.models import Ticket
    with SessionLocal() as db:
        t = db.query(Ticket).filter_by(number=n).one(); t.desk = "it"; db.commit()
    _work(client, n)
    r = _resolve(client, n, resolution_notes="Replaced the cable", resolution_type="deletion")
    assert r.status_code == 200
    assert client.get(f"{API}/{n}", headers=auth("admin")).json()["resolution_type"] is None   # not asked for IT


def test_satisfaction_list_matches_the_kpi(client):
    n = make_ticket(client, code="ERP_APP", subject="Rate me please")["number"]
    _work(client, n)
    assert _resolve(client, n, resolution_notes="All fixed now", resolution_type="erp_issue").status_code == 200
    r = client.post(f"{API}/{n}/rating", headers=auth("employee"), json={"rating": 2, "comment": "Took too long"})
    assert r.status_code in (200, 201), r.text
    ops = client.get("/api/v1/dashboard/ops", params={"desk": "all"}, headers=auth("admin")).json()["historical"]
    lst = client.get("/api/v1/dashboard/ratings", params={"desk": "all"}, headers=auth("admin")).json()
    assert lst["count"] == ops["csat_responses"] and lst["average"] == ops["csat_average"]
    row = next(x for x in lst["items"] if x["number"] == n)
    assert row["rating"] == 2 and row["comment"] == "Took too long" and row["employee"]["name"]
    low = client.get("/api/v1/dashboard/ratings", params={"desk": "all", "rating": 2}, headers=auth("admin")).json()
    assert all(x["rating"] <= 2 for x in low["items"]) and any(x["number"] == n for x in low["items"])
    assert client.get("/api/v1/dashboard/ratings", headers=auth("employee")).status_code == 403
