"""Internal notes, internal files and the root cause: IT administrators only — never the Managing Director,
managers or employees, and never in their exports."""
import io

from openpyxl import load_workbook

from tests.conftest import auth, make_ticket
from tests.test_email_notifications import _hdr, _real_user

API = "/api/v1/tickets"
NOTE = "IT-only: vendor quote Rs 4,500"


def _setup(client):
    t = make_ticket(client, subject="Internal note privacy")
    n = t["number"]
    a = auth("admin")
    client.post(f"{API}/{n}/comments", headers=a, json={"body": NOTE, "is_internal": True})
    client.post(f"{API}/{n}/attachments", headers=a, data={"is_internal": "true"},
                files={"file": ("quote.pdf", b"%PDF-1.4 secret", "application/pdf")})
    v = client.get(f"{API}/{n}", headers=a).json()["version"]
    v = client.post(f"{API}/{n}/status", headers=a, json={"to_status": "IN_PROGRESS", "expected_version": v}).json()["version"]
    r = client.post(f"{API}/{n}/status", headers=a, json={"to_status": "RESOLVED", "resolution_type": "erp_issue", "root_cause": "Faulty RAM stick",
                                                           "resolution_notes": "Replaced memory", "expected_version": v})
    assert r.status_code == 200, r.text
    return n


def _viewers():
    md = _real_user("in.md@visioninfra.co.in", "In Md", "top_management")
    l1 = _real_user("in.l1@visioninfra.co.in", "In Lone", "manager_l1")
    return {"Managing Director": _hdr(md), "Manager L1": _hdr(l1), "employee": auth("employee")}


def test_only_it_admins_read_internal_notes_files_and_root_cause(client):
    n = _setup(client)
    a = auth("admin")
    # IT administrator sees everything
    assert NOTE in [c["body"] for c in client.get(f"{API}/{n}/comments", headers=a).json()]
    assert "quote.pdf" in [x["original_name"] for x in client.get(f"{API}/{n}/attachments", headers=a).json()]
    assert client.get(f"{API}/{n}", headers=a).json()["root_cause"] == "Faulty RAM stick"
    assert client.get(f"{API}/{n}", headers=a).json()["can_comment_internal"] is True
    internal_file = next(x for x in client.get(f"{API}/{n}/attachments", headers=a).json() if x["original_name"] == "quote.pdf")

    for who, h in _viewers().items():
        full = client.get(f"{API}/{n}/full", headers=h)
        assert full.status_code == 200, who
        text = full.text
        assert NOTE not in text and "quote.pdf" not in text and "Faulty RAM stick" not in text, who
        assert NOTE not in [c["body"] for c in client.get(f"{API}/{n}/comments", headers=h).json()], who
        assert "quote.pdf" not in [x["original_name"] for x in client.get(f"{API}/{n}/attachments", headers=h).json()], who
        assert client.get(f"{API}/{n}/attachments/{internal_file['id']}", headers=h).status_code == 404, who
        d = client.get(f"{API}/{n}", headers=h).json()
        assert d["root_cause"] is None and d["can_comment_internal"] is False, who
        r = client.post(f"{API}/{n}/comments", headers=h, json={"body": "let me add a note", "is_internal": True})
        assert r.status_code == 403, who


def test_internal_content_left_out_of_reports(client):
    n = _setup(client)
    v = _viewers()
    for who in ("Managing Director", "Manager L1"):
        h = v[who]
        wb = load_workbook(io.BytesIO(client.get(f"{API}/export.xlsx", params={"desk": "all"}, headers=h).content))
        cells = [str(c.value) for row in wb["Tickets"].iter_rows() for c in row if c.value is not None]
        assert "Faulty RAM stick" not in cells and not any("quote.pdf" in c for c in cells), who
        csv = client.get(f"{API}/export.csv", params={"desk": "all"}, headers=h).text
        assert "Faulty RAM stick" not in csv and NOTE not in csv, who
    # the IT administrator's export still has the root cause (and never the note text itself)
    a = auth("admin")
    wb = load_workbook(io.BytesIO(client.get(f"{API}/export.xlsx", params={"desk": "all"}, headers=a).content))
    cells = [str(c.value) for row in wb["Tickets"].iter_rows() for c in row if c.value is not None]
    assert "Faulty RAM stick" in cells and NOTE not in cells
