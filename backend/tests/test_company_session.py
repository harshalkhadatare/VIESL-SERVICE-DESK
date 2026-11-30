"""Company of each user (three group companies) and sign-out after 3 hours idle."""
import io
from datetime import timedelta

from openpyxl import load_workbook
from sqlalchemy import select, update

from app.core.database import SessionLocal
from app.models import RefreshToken, User, utcnow
from tests.conftest import EMAILS, auth, category_id
from tests.test_email_notifications import _hdr, _real_user
from tests.test_tasks_v3 import _setup
from tests.test_user_import import imp, xlsx

H = {"X-Requested-With": "fetch"}


def _set_company(email, company):
    with SessionLocal() as db:
        db.execute(update(User).where(User.email == email).values(company=company))
        db.commit()


def test_company_list_and_user_create_edit_filter(client):
    assert client.get("/api/v1/meta/companies", headers=auth("employee")).json() == [
        "Vision Infra Equipment Solutions Limited", "Bright Vision Infra", "GlobalInfra Equipment"]
    base = {"full_name": "Company Person", "employee_code": "CO-1", "role": "employee", "password": "Start@123"}
    r = client.post("/api/v1/admin/users", json={**base, "company": "Acme"}, headers=auth("admin"))
    assert r.status_code == 422 and "Vision Infra Equipment Solutions Limited" in r.json()["error"]["message"]
    r = client.post("/api/v1/admin/users", json={**base, "company": "bright vision infra"}, headers=auth("admin"))
    assert r.status_code == 201 and r.json()["company"] == "Bright Vision Infra"
    uid = r.json()["id"]
    r = client.patch(f"/api/v1/admin/users/{uid}", json={"company": "GlobalInfra Equipment"}, headers=auth("admin"))
    assert r.json()["company"] == "GlobalInfra Equipment"
    rows = client.get("/api/v1/admin/users", params={"company": "GlobalInfra Equipment", "page_size": 100},
                      headers=auth("admin")).json()["items"]
    assert [u["employee_code"] for u in rows] == ["CO-1"]
    nones = client.get("/api/v1/admin/users", params={"company": "none", "page_size": 100}, headers=auth("admin")).json()
    assert all(u["company"] is None for u in nones["items"]) and nones["total"] > 0
    r = client.patch(f"/api/v1/admin/users/{uid}", json={"company": None}, headers=auth("admin"))
    assert r.json()["company"] is None


def test_company_in_import_and_export(client):
    r = imp(client, xlsx([("USER_ID", "USER_NAME", "COMPANY"), ("80001", "Asha Vyas", "globalinfra equipment pvt ltd"),
                          ("80002", "Bad Co", "Tata Steel"), ("80003", "No Co", None)])).json()
    assert r["created"] == 2 and r["error_count"] == 1 and "Company must be one of" in r["errors"][0]["message"]
    with SessionLocal() as db:
        assert db.scalar(select(User.company).where(User.employee_code == "80001")) == "GlobalInfra Equipment"
    wb = load_workbook(io.BytesIO(client.get("/api/v1/admin/users/export.xlsx", headers=auth("admin")).content))
    ws = wb["Users"]
    head = [c.value for c in ws[1]]
    ci, ei = head.index("COMPANY"), head.index("EMPLOYEE_ID *")
    row = next(r for r in ws.iter_rows(min_row=2) if r[ei].value == "80001")
    assert row[ci].value == "GlobalInfra Equipment"
    other = next(r for r in ws.iter_rows(min_row=2) if r[ei].value == "80003")
    other[ci].value = "Vision Infra Equipment Solutions Limited"
    b = io.BytesIO()
    wb.save(b)
    pv = imp(client, b.getvalue(), dry=True).json()
    assert pv["updated"] == 1 and pv["preview"][0]["changes"] == ["Company: (blank) → Vision Infra Equipment Solutions Limited"]
    imp(client, b.getvalue())
    with SessionLocal() as db:
        assert db.scalar(select(User.company).where(User.employee_code == "80003")) == "Vision Infra Equipment Solutions Limited"


def test_company_on_tickets_filter_and_excel(client):
    _set_company(EMAILS["employee"], "Bright Vision Infra")
    r = client.post("/api/v1/tickets", headers=auth("employee"), json={
        "subject": "Company test laptop", "description": "Laptop does not start at all", "category_id": category_id("QUERY")})
    assert r.status_code == 201, r.text
    num = r.json()["number"]
    assert r.json()["requester_company"] == "Bright Vision Infra"
    got = client.get("/api/v1/tickets", params={"scope": "all", "desk": "all", "company": "Bright Vision Infra",
                                                "page_size": 100}, headers=auth("admin")).json()["items"]
    assert num in [t["number"] for t in got] and all(t["requester_company"] == "Bright Vision Infra" for t in got)
    other = client.get("/api/v1/tickets", params={"scope": "all", "desk": "all", "company": "GlobalInfra Equipment",
                                                  "page_size": 100}, headers=auth("admin")).json()["items"]
    assert num not in [t["number"] for t in other]
    wb = load_workbook(io.BytesIO(client.get("/api/v1/tickets/export.xlsx", params={"desk": "all"},
                                             headers=auth("admin")).content))
    ws = wb["Tickets"]
    hr = next(i for i, r in enumerate(ws.iter_rows(values_only=True), start=1) if r[0] == "Ticket No.")
    head = [c.value for c in ws[hr]]
    row = next(r for r in ws.iter_rows(min_row=hr + 1, values_only=True) if r[0] == num)
    assert row[head.index("Company")] == "Bright Vision Infra"
    summary = [r[0] for r in wb["Summary"].iter_rows(values_only=True) if r[0]]
    assert "By company" in summary and "   Bright Vision Infra" in summary
    csv = client.get("/api/v1/tickets/export.csv", params={"desk": "all", "company": "Bright Vision Infra"},
                     headers=auth("admin")).text
    assert "Company" in csv.splitlines()[0] and "Bright Vision Infra" in csv
    _set_company(EMAILS["employee"], None)


def test_company_in_task_excel(client):
    mgr, emp, n = _setup(client, "company")
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == mgr).values(company="Vision Infra Equipment Solutions Limited"))
        db.execute(update(User).where(User.id == emp).values(company="GlobalInfra Equipment"))
        db.commit()
    r = client.get("/api/v1/tasks/export.xlsx", params={"view": "by_me", "status": "all"}, headers=_hdr(mgr))
    ws = load_workbook(io.BytesIO(r.content))["Tasks"]
    head = [c.value for c in ws[4]]
    row = next(r for r in ws.iter_rows(min_row=5, values_only=True) if r[0] == n)
    assert row[head.index("Assigner company")] == "Vision Infra Equipment Solutions Limited" and row[head.index("Assignee company")] == "GlobalInfra Equipment"


def test_signed_out_after_3_hours_idle(client):
    _real_user("idle.person@visioninfra.co.in", "Idle Person", "employee")
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == "idle.person@visioninfra.co.in"))
        u.employee_code = "IDLE-1"
        from app.core.security import set_user_password
        set_user_password(u, "Start@123")
        db.commit()
    assert client.get("/api/v1/brand").json()["idle_timeout_minutes"] == 180
    r = client.post("/api/v1/auth/login", json={"email": "IDLE-1", "password": "Start@123"}, headers=H)
    assert r.status_code == 200
    # active within 3 hours: the session continues
    with SessionLocal() as db:
        db.execute(update(RefreshToken).where(RefreshToken.revoked_at.is_(None))
                   .values(created_at=utcnow() - timedelta(minutes=170)))
        db.commit()
    assert client.post("/api/v1/auth/refresh", headers=H).status_code == 200
    # nothing for more than 3 hours: signed out, and the old cookie stays dead
    with SessionLocal() as db:
        db.execute(update(RefreshToken).where(RefreshToken.revoked_at.is_(None))
                   .values(created_at=utcnow() - timedelta(minutes=181)))
        db.commit()
    r = client.post("/api/v1/auth/refresh", headers=H)
    assert r.status_code == 401 and r.json()["error"]["code"] == "session_idle"
    assert "3 hours without activity" in r.json()["error"]["message"]
    assert client.post("/api/v1/auth/refresh", headers=H).status_code == 401


def test_old_short_names_and_spellings_still_work():
    from app.core.companies import normalize_company as n
    assert n("Vision Infra") == n("VIESL") == n("vision infra equipment solutions ltd") == "Vision Infra Equipment Solutions Limited"
    assert n("Global Infra") == n("GLOBALINFRA EQUIPMENT") == n("Globalinfra Equipment Pvt. Ltd.") == "GlobalInfra Equipment"
    assert n("bright vision") == "Bright Vision Infra"
