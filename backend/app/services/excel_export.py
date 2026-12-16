"""Professional Excel (.xlsx) export of the ticket list: title block, coloured header, borders, zebra rows,
fitted column widths, filters on every column, frozen header, and colour-coded status / priority / SLA."""
import io
from datetime import datetime
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

DESK_NAME = {"it": "IT", "erp": "ERP-IT", "both": "IT + ERP-IT"}

NAVY = "0B2545"
BLUE = "1D5FC4"
LIGHT = "E4EEFB"
ZEBRA = "F6F9FD"
GRID = "C9D6E6"
PRIO_FILL = {"P1": ("FDECEB", "B42318"), "P2": ("FDF1DC", "A15C07"), "P3": ("E4EEFB", "1D5FC4")}
STATUS_FONT = {"RESOLVED": "157A52", "CLOSED": "55657A", "CANCELLED": "55657A", "PENDING_EMPLOYEE": "A15C07",
               "PENDING_VENDOR": "A15C07", "PENDING_APPROVAL": "A15C07", "PENDING_CHANGE": "A15C07",
               "REOPENED": "A15C07"}

# (header, width, getter) — width in Excel character units
COLUMNS = [
    ("Ticket No.", 17), ("Raised on", 17), ("IT team", 12), ("Category", 28), ("Subcategory", 22),
    ("Subject", 46), ("Status", 17), ("Priority", 12), ("Raised by", 22), ("Employee ID", 13),
    ("Company", 34), ("Dept. category", 20), ("Department", 24), ("Assigned to", 22), ("Assignee ID", 13), ("Resolved on", 17),
    ("Resolution type", 16), ("Resolution notes", 40), ("Root cause", 34), ("Deadline", 12),
    ("Attachments", 13), ("File names", 34), ("Attachment link", 18),
]
RESOLUTION_TYPES = {"erp_issue": "ERP Issue", "deletion": "Deletion", "master_data": "Master Data"}
COL = {name: i for i, (name, _w) in enumerate(COLUMNS, start=1)}   # header → column number
WRAP = {COL["Subject"], COL["Resolution notes"], COL["Root cause"], COL["File names"]}


def _dept(t):
    """The requester's department (as set in Users & roles), falling back to the one stored on the ticket."""
    return (t.requester.department if t.requester and t.requester.department else None) or t.department


def _sla(t) -> str:
    if not t.sla:
        return ""
    if t.status_code in ("RESOLVED", "CLOSED", "CANCELLED"):
        return "Late" if t.sla.resolution_breached else "On time"
    if t.sla.paused_at:
        return "Paused"
    return "Overdue" if t.sla.resolution_breached else "On track"


def build_ticket_workbook(tickets, *, tz: str, company: str, title: str, filters_text: str,
                          files: dict | None = None, base_url: str = "", internal: bool = False) -> bytes:
    """files = {ticket_id: [file names]}; the link opens the ticket's files in the portal (sign-in required).
    internal=False (anyone but an IT administrator): the root cause, an internal field, is left out."""
    files = files or {}
    z = ZoneInfo(tz)
    wb = Workbook()
    ws = wb.active
    ws.title = "Tickets"
    thin = Side(style="thin", color=GRID)
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ncol = len(COLUMNS)
    last = get_column_letter(ncol)

    # ---- title block (rows 1–3)
    ws.merge_cells(f"A1:{last}1")
    ws["A1"] = f"{company} — {title}"
    ws["A1"].font = Font(name="Calibri", size=15, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor=NAVY)
    ws["A1"].alignment = Alignment(vertical="center", indent=1)
    ws.row_dimensions[1].height = 30
    ws.merge_cells(f"A2:{last}2")
    ws["A2"] = (f"Generated {datetime.now(z).strftime('%d %b %Y, %H:%M')} ({tz})  ·  {len(tickets)} tickets"
                + (f"  ·  Filters: {filters_text}" if filters_text else ""))
    ws["A2"].font = Font(name="Calibri", size=10, italic=True, color="4A5C74")
    ws["A2"].fill = PatternFill("solid", fgColor=LIGHT)
    ws["A2"].alignment = Alignment(vertical="center", indent=1)
    ws.row_dimensions[2].height = 20

    # ---- header (row 4)
    hdr = 4
    for i, (name, width) in enumerate(COLUMNS, start=1):
        c = ws.cell(row=hdr, column=i, value=name)
        c.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=BLUE)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[hdr].height = 24

    # ---- data
    for r, t in enumerate(tickets, start=hdr + 1):
        values = [
            t.number,
            t.created_at.astimezone(z).replace(tzinfo=None),
            DESK_NAME.get(t.desk, t.desk),
            t.category_label if t.category else "",
            t.subcategory.name if t.subcategory else "",
            t.subject,
            t.status.name,
            f"{t.priority.code} · {t.priority.name}",
            t.requester.full_name if t.requester else "",
            t.requester.employee_code if t.requester else "",
            (t.requester.company if t.requester else None) or "",
            (_dept(t).category or "") if _dept(t) else "",
            _dept(t).name if _dept(t) else "",
            t.assignee.full_name if t.assignee else "Unassigned",
            t.assignee.employee_code if t.assignee else "",
            t.resolved_at.astimezone(z).replace(tzinfo=None) if t.resolved_at else None,
            RESOLUTION_TYPES.get(t.resolution_type or "", ""),
            t.resolution_notes or "",
            (t.root_cause or "") if internal else "IT only",
            _sla(t),
            f"Yes ({len(files.get(t.id, []))})" if files.get(t.id) else "No",
            ", ".join(files.get(t.id, [])),
            "Open files" if files.get(t.id) else "",
        ]
        zebra = PatternFill("solid", fgColor=ZEBRA) if (r - hdr) % 2 == 0 else None
        for i, v in enumerate(values, start=1):
            if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
                v = "'" + v   # never let user text become a formula
            c = ws.cell(row=r, column=i, value=v)
            c.border = border
            c.font = Font(name="Calibri", size=10.5)
            c.alignment = Alignment(vertical="center", wrap_text=(i in WRAP))
            if zebra:
                c.fill = zebra
        ws.cell(row=r, column=1).font = Font(name="Consolas", size=10.5, bold=True, color=BLUE)
        for col in (COL["Raised on"], COL["Resolved on"]):
            ws.cell(row=r, column=col).number_format = "dd-mmm-yyyy hh:mm"
            ws.cell(row=r, column=col).alignment = Alignment(horizontal="center", vertical="center")
        for col in (COL["IT team"], COL["Employee ID"], COL["Assignee ID"], COL["Deadline"]):
            ws.cell(row=r, column=col).alignment = Alignment(horizontal="center", vertical="center")
        st = ws.cell(row=r, column=COL["Status"])
        st.font = Font(name="Calibri", size=10.5, bold=True, color=STATUS_FONT.get(t.status_code, BLUE))
        fill, color = PRIO_FILL.get(t.priority.code, PRIO_FILL["P3"])
        pc = ws.cell(row=r, column=COL["Priority"])
        pc.fill = PatternFill("solid", fgColor=fill)
        pc.font = Font(name="Calibri", size=10.5, bold=True, color=color)
        pc.alignment = Alignment(horizontal="center", vertical="center")
        sla = ws.cell(row=r, column=COL["Deadline"])
        sla.font = Font(name="Calibri", size=10.5, bold=True,
                        color={"Late": "B42318", "Overdue": "B42318", "On time": "157A52", "On track": "157A52"}.get(sla.value, "55657A"))
        if not internal:
            ws.cell(row=r, column=COL["Root cause"]).font = Font(name="Calibri", size=10.5, italic=True, color="98A2B3")
        elif t.status_code in ("RESOLVED", "CLOSED") and not t.root_cause:
            rc = ws.cell(row=r, column=COL["Root cause"], value="Not recorded")
            rc.font = Font(name="Calibri", size=10.5, italic=True, color="B42318")
        if not t.assignee:
            ws.cell(row=r, column=COL["Assigned to"]).font = Font(name="Calibri", size=10.5, italic=True, color="74859B")
        att = ws.cell(row=r, column=COL["Attachments"])
        att.alignment = Alignment(horizontal="center", vertical="center")
        att.font = Font(name="Calibri", size=10.5, bold=True, color="157A52" if files.get(t.id) else "74859B")
        ws.cell(row=r, column=COL["File names"]).alignment = Alignment(vertical="center", wrap_text=True)
        if files.get(t.id) and base_url:
            link = ws.cell(row=r, column=COL["Attachment link"])
            link.hyperlink = f"{base_url.rstrip('/')}/#/tickets/{t.number}/files"
            link.font = Font(name="Calibri", size=10.5, color=BLUE, underline="single")
            link.alignment = Alignment(horizontal="center", vertical="center")

    end_row = max(hdr + 1, hdr + len(tickets))
    # Excel table = filter buttons on every header + keeps working when rows are sorted/filtered
    if tickets:
        table = Table(displayName="Tickets", ref=f"A{hdr}:{last}{end_row}")
        table.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=False)
        ws.add_table(table)
    else:
        ws.auto_filter.ref = f"A{hdr}:{last}{hdr}"
        ws.cell(row=hdr + 1, column=1, value="No tickets match these filters.").font = Font(italic=True, color="74859B")
    ws.freeze_panes = f"B{hdr + 1}"          # header row and ticket number stay visible while scrolling
    ws.sheet_view.zoomScale = 100
    ws.sheet_view.showGridLines = False
    ws.print_title_rows = f"{hdr}:{hdr}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    # ---- summary sheet
    s = wb.create_sheet("Summary")
    s["A1"] = f"{company} — summary"
    s["A1"].font = Font(size=14, bold=True, color=NAVY)
    rows = [("Total tickets", len(tickets))]
    for label, key in (("By company", lambda t: (t.requester.company if t.requester else None) or "Not set"),
                       ("By IT team", lambda t: DESK_NAME.get(t.desk, t.desk)),
                       ("By status", lambda t: t.status.name), ("By priority", lambda t: t.priority.code),
                       ("By department category", lambda t: (_dept(t).category if _dept(t) else None) or "Not set")):
        counts: dict[str, int] = {}
        for t in tickets:
            counts[key(t)] = counts.get(key(t), 0) + 1
        rows.append((label, None))
        rows += [(f"   {k}", v) for k, v in sorted(counts.items())]
    for i, (k, v) in enumerate(rows, start=3):
        a, b = s.cell(row=i, column=1, value=k), s.cell(row=i, column=2, value=v)
        a.border = b.border = border
        if v is None:
            a.font = Font(bold=True, color="FFFFFF")
            a.fill = b.fill = PatternFill("solid", fgColor=BLUE)
        b.alignment = Alignment(horizontal="center")
    s.column_dimensions["A"].width = 28
    s.column_dimensions["B"].width = 12
    s.sheet_view.showGridLines = False

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
