"""🖨 Print / PDF: one A4 page for every ticket, anyone who can open the ticket can print it,
and nothing internal is ever on the page."""
import io

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models import AuditTrail, Ticket
from tests.conftest import auth, make_ticket

pypdf = pytest.importorskip("pypdf")
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _pdf(client, n, who="employee"):
    r = client.get(f"/api/v1/tickets/{n}/pdf", headers=auth(who))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf" and f'{n}.pdf' in r.headers["content-disposition"]
    doc = pypdf.PdfReader(io.BytesIO(r.content))
    return len(doc.pages), " ".join(p.extract_text() for p in doc.pages)


def test_employee_prints_own_ticket_one_page_nothing_internal(client):
    t = make_ticket(client, subject="Printer prints blank pages", description="Since Monday the HP printer prints blank.")
    n = t["number"]
    client.post(f"/api/v1/tickets/{n}/attachments", headers=auth("employee"), files={"file": ("gatepass_GP77.png", PNG, "image/png")})
    client.post(f"/api/v1/tickets/{n}/attachments", headers=auth("admin"), data={"is_internal": "true"},
                files={"file": ("vendor_quote_SECRET.png", PNG, "image/png")})
    client.post(f"/api/v1/tickets/{n}/comments", headers=auth("admin"), json={"body": "INTERNAL-XYZ note", "is_internal": True})
    pages, text = _pdf(client, n)
    assert pages == 1
    assert "VISION INFRA EQUIPMENT SOLUTIONS LIMITED" in text and n in text
    assert "Printer prints blank pages" in text and "HP printer prints blank" in text
    assert "gatepass_GP77.png" in text and "PNG image" in text and "Yes — 1 file" in text
    assert "SECRET" not in text and "INTERNAL-XYZ" not in text            # nothing internal, even for admins
    assert "SECRET" not in _pdf(client, n, "admin")[1]
    # recorded in the audit trail
    with SessionLocal() as db:
        assert db.scalar(select(AuditTrail).where(AuditTrail.record_number == n, AuditTrail.action == "Printed (PDF)"))


def test_no_files_and_other_people_cannot_print(client):
    t = make_ticket(client, subject="No files here")
    pages, text = _pdf(client, t["number"])
    assert pages == 1 and "No — no files attached" in text
    assert client.get(f"/api/v1/tickets/{t['number']}/pdf", headers=auth("employee2")).status_code == 404


def test_very_long_ticket_still_one_page(client):
    long = "\n".join(f"Line {i}: " + "the ERP screen freezes when saving the GRN with many items " * 3 for i in range(38))
    t = make_ticket(client, subject=("Long subject " * 15).strip(), description=long)
    with SessionLocal() as db:
        x = db.scalar(select(Ticket).where(Ticket.number == t["number"]))
        x.resolution_notes = "Fixed. " * 300
        db.commit()
    pages, text = _pdf(client, t["number"])
    assert pages == 1 and "shortened" in text


def test_long_unbroken_text_wraps_inside_its_cell():
    from reportlab.pdfbase import pdfmetrics

    from app.services.ticket_pdf import _register_fonts, wrap
    _register_fonts()
    width = 120
    for text in ("asst.manager_purchase@visioninfraindia.com", "GRNSR2627002273PAVG12627001433SOPAV2627000220",
                 "Rental_Invoice_INV-PUN-2026-04417_final_copy_signed.pdf", "short words only here"):
        lines = wrap(text, width, "DV", 8.6)
        assert all(pdfmetrics.stringWidth(ln, "DV", 8.6) <= width for ln in lines), lines
        assert "".join(lines).replace(" ", "") == text.replace(" ", "")      # nothing lost
    assert wrap("asst.manager_purchase@visioninfraindia.com", width, "DV", 8.6)[0].endswith(("_", ".", "@"))


def test_form_never_runs_into_the_signature_lines(client):
    """Whatever the length, the body ends above the signature lines."""
    from types import SimpleNamespace as NS

    from app.services import ticket_pdf as tp
    seen = {}
    real = tp._Form.rows

    def spy(self, y, rows, cols=2):
        y2 = real(self, y, rows, cols)
        if self.draw:
            seen["last"] = y2
        return y2
    tp._Form.rows = spy
    try:
        for n_lines in (3, 20, 38):
            desc = "\n".join("Please delete GRN GRNSR2627002273 and gate entry PAVG12627001433 — duplicate entry." for _ in range(n_lines))
            t = make_ticket(client, subject="Delete GRN / gate entry", description=desc[:7900])
            r = client.get(f"/api/v1/tickets/{t['number']}/pdf", headers=auth("employee"))
            assert r.status_code == 200
            assert seen["last"] >= tp.BOTTOM - 0.5, (n_lines, seen["last"])
    finally:
        tp._Form.rows = real
