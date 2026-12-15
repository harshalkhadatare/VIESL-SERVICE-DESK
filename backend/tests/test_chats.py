"""💬 Chats: tickets as WhatsApp-style conversations, newest first, red unread count, private notes stay private."""
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models import Ticket
from tests.conftest import auth, make_ticket

C = "/api/v1/chats"


def _chats(client, who="employee", **q):
    r = client.get(C, params=q, headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


def test_reply_shows_as_unread_chat_and_opening_clears_it(client):
    t = make_ticket(client, subject="Outlook keeps asking for password")
    n = t["number"]
    assert all(x["number"] != n for x in _chats(client)["items"])          # no messages yet → no chat
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "Please restart Outlook once."})
    me = _chats(client)
    row = next(x for x in me["items"] if x["number"] == n)
    assert row["unread"] == 1 and me["unread_chats"] >= 1
    assert row["last"]["body"] == "Please restart Outlook once." and row["last"]["mine"] is False
    assert client.get("/api/v1/live", headers=auth("employee")).json()["chats"] == me["unread_chats"]
    # open → messages, marked read (chat + bell)
    th = client.get(f"{C}/{n}", headers=auth("employee")).json()
    assert [m["body"] for m in th["messages"]] == ["Please restart Outlook once."] and th["can_reply"] is True
    assert next(x for x in _chats(client)["items"] if x["number"] == n)["unread"] == 0
    # reply from the chat window = a normal ticket reply; IT sees it as a new chat message
    r = client.post(f"{C}/{n}", headers=auth("employee"), json={"body": "Done, still asking."})
    assert r.status_code == 201 and r.json()["mine"] is True
    adm = next(x for x in _chats(client, "admin")["items"] if x["number"] == n)
    assert adm["last"]["body"] == "Done, still asking." and adm["last"]["mine"] is False
    # newest conversation first
    t2 = make_ticket(client, subject="Second chat")
    client.post(f"/api/v1/tickets/{t2['number']}/comments", headers=auth("admin"), json={"body": "Newest"})
    assert _chats(client)["items"][0]["number"] == t2["number"]
    assert {x["number"] for x in _chats(client, unread_only=True)["items"]} >= {t2["number"]}
    assert _chats(client, q="Outlook")["items"][0]["number"] == n


def test_internal_notes_and_other_people_stay_private(client):
    t = make_ticket(client, subject="VPN drops")
    n = t["number"]
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "Public answer"})
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "SECRET vendor note", "is_internal": True})
    th = client.get(f"{C}/{n}", headers=auth("employee")).json()
    assert all("SECRET" not in m["body"] for m in th["messages"])
    assert next(x for x in _chats(client)["items"] if x["number"] == n)["last"]["body"] == "Public answer"
    assert client.get(f"{C}/{n}", headers=auth("employee2")).status_code == 404
    assert all(x["number"] != n for x in _chats(client, "employee2")["items"])
    # IT admins see the internal note in the chat, marked as internal
    adm = client.get(f"{C}/{n}", headers=auth("admin")).json()
    assert any(m["internal"] and "SECRET" in m["body"] for m in adm["messages"])


def test_closed_ticket_chat_is_read_only(client):
    t = make_ticket(client, subject="Old issue")
    n = t["number"]
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "Fixed"})
    with SessionLocal() as db:
        x = db.scalar(select(Ticket).where(Ticket.number == n)); x.status_code = "CLOSED"; db.commit()
    th = client.get(f"{C}/{n}", headers=auth("employee")).json()
    assert th["can_reply"] is False and th["closed"] is True
    assert client.post(f"{C}/{n}", headers=auth("employee"), json={"body": "hello"}).status_code in (400, 409, 422)


def test_opening_the_ticket_page_clears_the_chat_badge(client):
    t = make_ticket(client, subject="Badge clears from ticket page")
    n = t["number"]
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "Hello"})
    assert next(x for x in _chats(client)["items"] if x["number"] == n)["unread"] == 1
    client.get(f"/api/v1/tickets/{n}/full", headers=auth("employee"))
    assert next(x for x in _chats(client)["items"] if x["number"] == n)["unread"] == 0


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def test_files_show_in_the_chat_like_whatsapp(client):
    t = make_ticket(client, subject="Screen flickers")
    n = t["number"]
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "Send a photo please"})
    r = client.post(f"/api/v1/tickets/{n}/attachments", headers=auth("employee"), files={"file": ("screen.png", PNG, "image/png")})
    assert r.status_code == 201
    client.post(f"/api/v1/tickets/{n}/attachments", headers=auth("employee"),
                files={"file": ("report.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")})
    th = client.get(f"{C}/{n}", headers=auth("employee")).json()
    kinds = [(m["file"] or {}).get("kind") for m in th["messages"]]
    assert kinds == [None, "image", "pdf"]                          # in time order, after the message
    assert th["messages"][1]["mine"] is True and th["messages"][1]["file"]["name"] == "screen.png"
    row = next(x for x in _chats(client)["items"] if x["number"] == n)
    assert row["last"]["file"] == "pdf" and row["last"]["body"] == "report.pdf" and row["last"]["mine"] is True
    # an internal file never shows to the employee
    client.post(f"/api/v1/tickets/{n}/attachments", headers=auth("admin"), data={"is_internal": "true"},
                files={"file": ("secret_quote.png", PNG, "image/png")})
    assert all((m["file"] or {}).get("name") != "secret_quote.png"
               for m in client.get(f"{C}/{n}", headers=auth("employee")).json()["messages"])
