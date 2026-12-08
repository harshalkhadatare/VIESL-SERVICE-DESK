"""Dashboard → Today: tickets raised today and resolved today, and the matching ticket-list filters."""
from tests.conftest import auth, make_ticket


def test_today_module_and_filters(client):
    before = client.get("/api/v1/dashboard/ops", headers=auth("admin")).json()["today"]
    t = make_ticket(client, subject="Raised today for the dashboard")
    after = client.get("/api/v1/dashboard/ops", headers=auth("admin")).json()["today"]
    assert after["raised"] == before["raised"] + 1
    assert len(after["hours"]) == 24 and sum(h["raised"] for h in after["hours"]) == after["raised"]
    assert after["latest_raised"][0]["number"] == t["number"]
    for k in ("resolved", "raised_yesterday", "resolved_yesterday", "closed", "raised_still_open",
              "raised_unassigned", "raised_solved", "now_hour", "latest_resolved"):
        assert k in after
    rows = client.get("/api/v1/tickets", params={"today": "raised", "page_size": 100}, headers=auth("admin")).json()
    assert any(x["number"] == t["number"] for x in rows["items"])
    res = client.get("/api/v1/tickets", params={"today": "resolved", "page_size": 100}, headers=auth("admin")).json()
    assert all(x["number"] != t["number"] for x in res["items"])
    assert client.get("/api/v1/tickets", params={"today": "bogus"}, headers=auth("admin")).status_code == 422
