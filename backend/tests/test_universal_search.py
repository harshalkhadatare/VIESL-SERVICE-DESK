"""Universal search: tickets are found by words in the description, messages, file names, ERP details …
— but never through text the searcher isn't allowed to read (internal notes, other people's tasks)."""
from tests.conftest import EMAILS, auth, make_ticket, user_id
from tests.test_email_notifications import _hdr, mail  # noqa: F401  (fixture)
from tests.conftest import grant_role
from tests.test_tasks import API as TASKS, _new, _people

T = "/api/v1/tickets"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _numbers(client, q, who="admin"):
    r = client.get(T, params={"q": q, "page_size": 100}, headers=auth(who))
    assert r.status_code == 200, r.text
    return {i["number"]: i for i in r.json()["items"]}


def test_ticket_found_by_description_message_file_and_erp_ref(client):
    t = make_ticket(client, subject="Serial number not printing",
                    description="Machine serial LSEXW2627005702 is missing on the rental invoice.")
    n = t["number"]
    hit = _numbers(client, "lsexw2627005702")          # any case
    assert n in hit and hit[n]["match_where"] == "Description" and "LSEXW2627005702" in hit[n]["match_text"]
    assert n in _numbers(client, "LSEXW2627005702", who="employee")   # the requester finds it too

    client.post(f"{T}/{n}/comments", headers=auth("admin"), json={"body": "Patched invoice template INV-TPL-778."})
    assert _numbers(client, "INV-TPL-778")[n]["match_where"] == "Message"

    client.post(f"{T}/{n}/attachments", headers=auth("employee"), files={"file": ("gatepass_GP9911.png", PNG, "image/png")})
    assert _numbers(client, "GP9911")[n]["match_where"] == "Attachment"

    # % and _ are taken literally, not as wildcards
    assert n not in _numbers(client, "LSEXW%5702")

    # the top search bar says where it was found
    g = client.get("/api/v1/dashboard/search", params={"q": "LSEXW2627005702"}, headers=auth("admin")).json()
    row = next(x for x in g["tickets"] if x["number"] == n)
    assert row["where"] == "Description" and "LSEXW2627005702" in row["text"]


def test_internal_notes_only_searchable_by_it_admins(client):
    t = make_ticket(client, subject="Printer jam")
    n = t["number"]
    client.post(f"{T}/{n}/comments", headers=auth("admin"), json={"body": "Vendor quote QX-55120 pending", "is_internal": True})
    assert _numbers(client, "QX-55120")[n]["match_where"] == "Internal note"
    assert n not in _numbers(client, "QX-55120", who="employee")
    g = client.get("/api/v1/dashboard/search", params={"q": "QX-55120"}, headers=auth("employee")).json()
    assert all(x["number"] != n for x in g["tickets"])


def test_other_peoples_tickets_stay_hidden(client):
    t = make_ticket(client, subject="Private stuff", description="Code word ZEBRA-4471")
    assert t["number"] not in _numbers(client, "ZEBRA-4471", who="employee2")


def test_tasks_found_by_description_and_updates(client, mail):  # noqa: F811
    grant_role(EMAILS["employee"], "manager_l2")
    md, mgr, mgr2 = _people()
    t = _new(client, _hdr(mgr), user_id(EMAILS["employee"]), title="Quarterly stock audit",
             description="Check yard stock for machine LSEXW2627009999")
    found = client.get(TASKS, params={"q": "LSEXW2627009999"}, headers=_hdr(mgr)).json()
    assert any(x["number"] == t["number"] for x in found["items"])
    # someone who is not on the task never finds it by its private text
    other = client.get(TASKS, params={"q": "LSEXW2627009999"}, headers=_hdr(mgr2)).json()
    assert all(x["number"] != t["number"] for x in other["items"])
    g = client.get("/api/v1/dashboard/search", params={"q": "LSEXW2627009999"}, headers=_hdr(mgr)).json()
    assert any(x["number"] == t["number"] and x["where"] == "Description" for x in g["tasks"])
