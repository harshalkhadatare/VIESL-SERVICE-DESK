"""Notifications: the ticket's star shows (and can be set) on its notifications; read/unread per notice;
'mark as read' for one ticket's notifications from the ticket page."""
from tests.conftest import auth, make_ticket

N = "/api/v1/notifications"


def _mine(client, **q):
    return client.get(N, params={"page_size": 100, **q}, headers=auth("employee")).json()


def test_star_read_and_ticket_mark_read(client):
    t = make_ticket(client, subject="Star in notifications")
    n = t["number"]
    for msg in ("First reply", "Second reply"):
        client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": msg})
    about = [x for x in _mine(client)["items"] if x["ticket_number"] == n]
    assert len(about) >= 2 and all(x["starred"] is False for x in about)
    # starring the ticket (from the notification's ☆ = the ticket's own star) shows on all its notifications
    assert client.put(f"/api/v1/tickets/{n}/star", json={"starred": True}, headers=auth("employee")).status_code == 200
    about = [x for x in _mine(client)["items"] if x["ticket_number"] == n]
    assert all(x["starred"] is True for x in about)
    starred = _mine(client, starred_only=True)["items"]
    assert starred and all(x["ticket_number"] == n for x in starred)
    assert client.get(f"/api/v1/tickets/{n}", headers=auth("employee")).json()["starred"] is True
    # someone else's star is their own
    assert all(x.get("starred") in (False, None) for x in client.get(N, headers=auth("admin")).json()["items"]
               if x["ticket_number"] == n)
    # mark one read, then unread again — without opening the ticket
    one = about[0]["id"]
    assert client.post(f"{N}/{one}/read", headers=auth("employee")).status_code == 204
    assert next(x for x in _mine(client)["items"] if x["id"] == one)["is_read"] is True
    assert client.post(f"{N}/{one}/unread", headers=auth("employee")).status_code == 204
    assert next(x for x in _mine(client)["items"] if x["id"] == one)["is_read"] is False
    assert client.post(f"{N}/{one}/unread", headers=auth("admin")).status_code == 404     # not yours
    # from the ticket page: count my unread notices about it, then mark them all read
    assert _mine(client, ticket=n, unread_only=True)["total"] >= 2
    r = client.post(f"{N}/read-ticket/{n}", headers=auth("employee")).json()
    assert r["marked"] >= 2 and _mine(client, ticket=n, unread_only=True)["total"] == 0
