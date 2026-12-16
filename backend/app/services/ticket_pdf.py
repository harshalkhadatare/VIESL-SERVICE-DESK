"""🖨 Print a ticket: one A4 page in the "formal form" layout (bordered grid, like an ERP printout).

Header: Vision logo + VISION INFRA EQUIPMENT SOLUTIONS LIMITED. Then ticket no. / status, the employee who
raised it, ticket details, subject, description, ERP details (ERP tickets), resolution, attachments
(Yes/No, count, file name, format, size) and signature lines.

Only what everyone on the ticket may see goes on the page — never internal notes, internal files or the
root cause, whoever prints it. Always one page: long text is shortened, and if a ticket still has too much
text the whole form is set in a slightly smaller type until it fits.
"""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.core.companies import VISION

ASSETS = Path(__file__).resolve().parent.parent / "assets"
W, H = A4
M = 13 * mm                           # page margin (inside the double border)
BOTTOM = 32 * mm                      # content must stay above the signature lines
INK, MUTED, GRID, BAND = colors.black, colors.HexColor("#444444"), colors.HexColor("#555555"), colors.HexColor("#f3f4f6")
DESKS = {"it": "IT", "erp": "ERP-IT", "both": "IT + ERP-IT"}
CLOSURE = {"confirmed": "Confirmed fixed by the employee", "staff": "Closed by IT", "cancelled": "Cancelled",
           "no_response": "Closed automatically — no reply from the employee"}
FORMATS = {"pdf": "PDF", "xlsx": "Excel", "xls": "Excel", "csv": "CSV", "docx": "Word", "doc": "Word",
           "pptx": "PowerPoint", "ppt": "PowerPoint", "png": "PNG image", "jpg": "JPG image", "jpeg": "JPG image",
           "gif": "GIF image", "webp": "WebP image", "bmp": "BMP image", "heic": "HEIC image", "txt": "Text"}
MAX_FILES = 8

_fonts = False


def _register_fonts() -> None:
    global _fonts
    if not _fonts:
        pdfmetrics.registerFont(TTFont("DV", str(ASSETS / "fonts" / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DVB", str(ASSETS / "fonts" / "DejaVuSans-Bold.ttf")))
        _fonts = True


def file_format(name: str, content_type: str | None = None) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return FORMATS.get(ext) or (ext.upper() if ext else (content_type or "File"))


def _size(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


def _cut(text: str | None, chars: int, lines: int) -> str:
    """Shorten very long text so the form stays on one page (and say so)."""
    if not text or not str(text).strip():
        return "—"
    text = str(text).replace("\r\n", "\n").strip()
    parts = [p for p in text.split("\n")]
    out = "\n".join(parts[:lines])
    if len(out) > chars:
        out = out[:chars].rsplit(" ", 1)[0]
    return out if out == text else out.rstrip() + " … (shortened — full text in the IT Service Desk)"


def wrap(text: str | None, width: float, font: str, size: float) -> list[str]:
    """Wrap text to fit a cell. Long unbroken words (emails, reference numbers, file names) are split
    across lines too — preferably after . _ - / @ — so nothing ever spills into the next cell."""
    out: list[str] = []
    fits = lambda s: pdfmetrics.stringWidth(s, font, size) <= width   # noqa: E731
    for block in (text or "—").split("\n"):
        line = ""
        for word in block.split(" "):
            cand = f"{line} {word}" if line else word
            if fits(cand):
                line = cand
                continue
            if line:
                out.append(line)
                line = ""
            while not fits(word):                     # one word wider than the cell: break it
                cut = 1
                while cut < len(word) and fits(word[:cut + 1]):
                    cut += 1
                soft = max((word.rfind(ch, 0, cut) for ch in "._-/@"), default=-1)
                if soft >= cut // 2:                  # break just after a separator when one is near
                    cut = soft + 1
                out.append(word[:cut])
                word = word[cut:]
            line = word
        out.append(line)
    return out or [""]


class _Form:
    """Draws (or, with draw=False, only measures) the bordered grid at a given type size."""

    def __init__(self, c, scale: float, draw: bool):
        self.c, self.s, self.draw = c, scale, draw
        self.fs, self.lead, self.lfs = 8.6 * scale, 11.5 * scale, 7.8 * scale

    def lines(self, text: str, width: float, font: str = "DV", size: float | None = None):
        return wrap(text, width, font, size or self.fs)

    def band(self, y, title):
        if self.draw:
            c = self.c
            c.setFillColor(BAND); c.setStrokeColor(GRID); c.setLineWidth(.6)
            c.rect(M - 1, y - 14 * self.s, W - 2 * M + 2, 14 * self.s, stroke=1, fill=1)
            c.setFont("DVB", 8.6 * self.s); c.setFillColor(INK); c.drawString(M + 4, y - 10 * self.s, title.upper())
        return y - 14 * self.s

    def rows(self, y, rows, cols=2):
        full = W - 2 * M + 2
        cw, lw = full / cols, 30 * mm
        for i in range(0, len(rows), cols):
            chunk = rows[i:i + cols]
            widths = [cw] * len(chunk)
            if len(chunk) < cols:            # a lone last cell takes the whole row
                widths = [full]
            hh = max(len(self.lines(v, wd - lw - 8)) * self.lead for (_, v), wd in zip(chunk, widths)) + 6 * self.s
            x = M - 1
            for (k, v), wd in zip(chunk, widths):
                if self.draw:
                    c = self.c
                    c.setStrokeColor(GRID); c.setLineWidth(.6)
                    c.rect(x, y - hh, wd, hh, stroke=1, fill=0); c.line(x + lw, y, x + lw, y - hh)
                    c.setFont("DVB", self.lfs); c.setFillColor(MUTED); c.drawString(x + 4, y - 11 * self.s, k)
                    c.setFont("DV", self.fs); c.setFillColor(INK)
                    yy = y - 11 * self.s
                    for ln in self.lines(v, wd - lw - 8):
                        c.drawString(x + lw + 4, yy, ln); yy -= self.lead
                x += wd
            y -= hh
        return y


def build_ticket_pdf(*, t, requester, attachments, viewer, tz: str | None) -> bytes:
    """t: TicketDetail as the viewer sees it; requester: the User who raised it; attachments: visible files."""
    _register_fonts()
    z = ZoneInfo(tz or "Asia/Kolkata")

    def when(d: datetime | None) -> str:
        return d.astimezone(z).strftime("%d %b %Y, %I:%M %p") if d else "—"

    def who(u) -> str:
        if not u:
            return "Not assigned"
        return f"{u.full_name} ({u.employee_code})" if getattr(u, "employee_code", None) else u.full_name

    dept = requester.department.name if requester.department else (t.department.name if t.department else None)
    loc = requester.location.name if requester.location else (t.location.name if t.location else None)
    employee = [("Name", requester.full_name), ("Employee ID", requester.employee_code or "—"),
                ("Designation", requester.job_title or "—"), ("Department", dept or "—"),
                ("Location", loc or "—"), ("Company", requester.company or t.requester_company or "—"),
                ("Email", requester.email or "—"), ("Phone", t.requester_phone or requester.phone or "—")]
    category = t.category.name + (f" › {t.subcategory.name}" if t.subcategory else "")
    details = [("IT department", DESKS.get(t.desk, t.desk)),
               ("Type", "Incident" if t.ticket_type == "incident" else "Service request"),
               ("Category", category), ("Priority", f"{t.priority.code} — {t.priority.name}"),
               ("Status", t.status.name), ("Team", t.support_group.name if t.support_group else "—"),
               ("Assigned to", who(t.assignee)), ("Raised on", when(t.created_at)),
               ("First response", when(t.first_response_at)), ("Resolved on", when(t.resolved_at)),
               ("Closed on", when(t.closed_at))]
    if t.closure_reason:
        details.append(("Closed because", CLOSURE.get(t.closure_reason, t.closure_reason)))
    erp = []
    if t.erp:
        e = t.erp
        exp_act = "   ".join(f"{k}: {v}" for k, v in (("Expected", e.expected_result), ("Actual", e.actual_result)) if v)
        erp = [(k, _cut(v, 260, 3)) for k, v in (
            ("ERP module", e.erp_module), ("Transaction", e.transaction_type), ("Reference no.", e.reference_no),
            ("Branch", e.company_branch), ("Error message", e.error_message), ("Expected / actual", exp_act),
            ("Business impact", e.business_impact)) if v]
    files = [a for a in attachments if not a.is_internal]
    att = [("Attached", f"Yes — {len(files)} file{'s' if len(files) != 1 else ''}" if files else "No — no files attached")]
    for i, a in enumerate(files[:MAX_FILES], 1):
        att.append((f"File {i}", f"{a.original_name}   ·   {file_format(a.original_name, a.content_type)}   ·   {_size(a.size_bytes)}"))
    if len(files) > MAX_FILES:
        att.append(("More", f"+ {len(files) - MAX_FILES} more file(s) — see the ticket in the IT Service Desk"))

    def make_sections(desc_chars: int, desc_lines: int, res_lines: int):
        out = [("Employee details (raised by)", employee, 2), ("Ticket details", details, 2),
               ("Subject", [("Title", _cut(t.subject, 300, 3))], 1),
               ("Description", [("Details", _cut(t.description, desc_chars, desc_lines))], 1)]
        if erp:
            out.append(("ERP details", erp, 2))
        if t.resolution_notes:
            rows = [("Action taken", _cut(t.resolution_notes, res_lines * 120, res_lines))]
            if t.resolution_type:
                rows.insert(0, ("Resolution type", {"erp_issue": "ERP Issue", "deletion": "Deletion",
                                                    "master_data": "Master Data"}.get(t.resolution_type, t.resolution_type)))
            out.append(("Resolution", rows, 1))
        out.append(("Attachments", att, 1))
        return out

    def body(c, scale, draw) -> float:
        f = _Form(c, scale, draw)
        y = H - 13 * mm - 23 * mm - 16
        for title, rows, cols in sections:
            y = f.band(y, title)
            y = f.rows(y, rows, cols)
        return y

    # The form grows with the text (every cell wraps and gets taller). To keep it on one page: show as much
    # of the description as fits, then use a slightly smaller type (down to 72 %) before shortening more.
    probe = canvas.Canvas(io.BytesIO(), pagesize=A4)
    for desc_chars, desc_lines, res_lines in ((3200, 34, 10), (2200, 24, 8), (1500, 16, 6), (900, 10, 4), (500, 6, 3)):
        sections = make_sections(desc_chars, desc_lines, res_lines)
        scale = 1.0
        while scale > 0.8 and body(probe, scale, False) < BOTTOM:
            scale -= 0.04
        if body(probe, scale, False) >= BOTTOM:
            break
        if desc_lines == 6:                        # last resort: smallest type
            while scale > 0.72 and body(probe, scale, False) < BOTTOM:
                scale -= 0.04

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"{t.number} — {t.subject}")
    c.setAuthor(VISION)
    c.setSubject("IT Service Desk — ticket report")
    c.setCreator("Vision Infra IT Service Desk")

    # double border
    c.setStrokeColor(INK); c.setLineWidth(1.4); c.rect(M - 3, 17 * mm, W - 2 * M + 6, H - 27 * mm)
    c.setLineWidth(.5); c.rect(M - 1, 17 * mm + 2, W - 2 * M + 2, H - 27 * mm - 4)
    # header: logo + company
    top = H - 13 * mm
    c.drawImage(ImageReader(str(ASSETS / "logo.png")), M + 3, top - 19 * mm, 18 * mm, 18 * mm * 599 / 640, mask="auto")
    c.setFont("DVB", 15); c.setFillColor(INK); c.drawCentredString(W / 2 + 8 * mm, top - 8 * mm, VISION.upper())
    c.setFont("DV", 9); c.setFillColor(MUTED); c.drawCentredString(W / 2 + 8 * mm, top - 13.5 * mm, "IT SERVICE DESK — TICKET REPORT")
    y = top - 23 * mm
    c.setLineWidth(.9); c.setStrokeColor(INK); c.line(M - 1, y, W - M + 1, y)
    # ticket no. / status bar
    c.setFillColor(colors.HexColor("#e5e7eb")); c.setStrokeColor(GRID)
    c.rect(M - 1, y - 16, W - 2 * M + 2, 16, stroke=1, fill=1)
    c.setFont("DVB", 9.5); c.setFillColor(INK)
    c.drawString(M + 4, y - 11, f"TICKET NO.: {t.number}")
    c.drawRightString(W - M - 4, y - 11, f"STATUS: {t.status.name.upper()}")

    body(c, scale, True)

    # signatures + footer
    c.setFont("DV", 8); c.setFillColor(MUTED)
    c.drawString(M + 4, 26 * mm, "Employee signature: ____________________")
    c.drawRightString(W - M - 4, 26 * mm, "IT signature & date: ____________________")
    printed = datetime.now(z).strftime("%d %b %Y, %I:%M %p")
    c.setFont("DV", 7.2)
    c.drawString(M, 11 * mm, f"Printed {printed} by {viewer.full_name}"
                 + (f" ({viewer.employee_code})" if viewer.employee_code else ""))
    c.drawRightString(W - M, 11 * mm, f"IT Service Desk · {t.number}")
    c.showPage()
    c.save()
    return buf.getvalue()
