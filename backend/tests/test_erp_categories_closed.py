"""ERP-IT: 'Delete Documents' category, 'Create New Bin' (renamed from 'New Bin', same row);
closed tickets show no Assign / Priority."""
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models import Category, Subcategory, Ticket
from tests.conftest import auth, make_ticket


def _cats(client):
    return {c["code"]: c for c in client.get("/api/v1/meta/catalog", headers=auth("employee")).json()["categories"]}


def test_delete_documents_and_create_new_bin(client):
    cats = _cats(client)
    d = cats["DELETE_DOC"]
    assert d["name"] == "Delete Documents" and d["desk"] == "erp"
    assert sorted(s["name"] for s in d["subcategories"]) == sorted([
        "Purchase Requisition / Indent / PR", "Purchase Order / PO", "Gate Entry", "GRN", "DC", "DC GRN",
        "Consumption / Issue Slip", "Log Sheet / Log Book", "Expense Booking", "Bank Related", "JV"])
    bins = [s["name"] for s in cats["BIN_CODE"]["subcategories"]]
    assert "Create New Bin" in bins and "New Bin" not in bins


def test_rename_keeps_existing_tickets(client):
    from app.seed import _rename_subcategory
    with SessionLocal() as db:
        cat = db.scalar(select(Category).where(Category.code == "BIN_CODE"))
        sub = db.scalar(select(Subcategory).where(Subcategory.category_id == cat.id, Subcategory.name == "Create New Bin"))
        sub.name = "New Bin"; db.commit(); sid = sub.id
        _rename_subcategory(db, "BIN_CODE", "New Bin", "Create New Bin"); db.commit()
        assert db.get(Subcategory, sid).name == "Create New Bin"     # same row → old tickets keep it


def test_closed_ticket_has_no_assign_or_priority(client):
    t = make_ticket(client, subject="Closed ticket buttons")
    n = t["number"]
    open_ = client.get(f"/api/v1/tickets/{n}", headers=auth("admin")).json()
    assert open_["can_assign"] is True and open_["can_set_priority"] is True
    with SessionLocal() as db:
        x = db.scalar(select(Ticket).where(Ticket.number == n)); x.status_code = "CLOSED"; db.commit()
    closed = client.get(f"/api/v1/tickets/{n}", headers=auth("admin")).json()
    assert closed["can_assign"] is False and closed["can_set_priority"] is False
