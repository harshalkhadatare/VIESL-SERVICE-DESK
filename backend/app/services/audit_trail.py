"""Audit trail: one readable row per action on a ticket or task (table `audit_trail`).

Written from the two places every change already passes through — ticket history (add_history) and task events
(_event) — plus replies and deletions. Meant for administrators reading the table in SQL; it is not shown in
the app. Rows are plain text (names, Employee IDs, numbers), so they outlive the ticket, task or user.
"""
import json
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AuditTrail, Task, Ticket, TicketStatus, User, utcnow

TICKET_ACTIONS = {
    "created": "Created", "assignee": "Assigned", "support_group": "Team changed", "desk": "IT department changed",
    "priority": "Priority changed", "link": "Linked ticket", "rating": "Rated", "sla": "SLA alert",
    "resolution_notes": "Resolution notes updated", "root_cause": "Root cause recorded",
}
STATUS_ACTIONS = {"RESOLVED": "Resolved", "CLOSED": "Closed", "CANCELLED": "Cancelled", "REOPENED": "Reopened"}
TASK_ACTIONS = {
    "created": "Created", "comment": "Message", "progress": "Progress updated", "submitted": "Submitted for approval",
    "approved": "Approved", "completed": "Completed", "returned": "Sent back for changes",
    "extension_requested": "More time requested", "extension_approved": "More time decided",
    "deadline": "Deadline changed", "reassigned": "Reassigned", "cancelled": "Cancelled", "file": "File added",
    "file_removed": "File removed", "title": "Title changed", "description": "Description changed",
    "priority": "Priority changed", "status": "Status changed",
}


def _person(db: Session, user_id: int | None) -> tuple[str, str | None]:
    u = db.get(User, user_id) if user_id else None
    return (u.full_name, u.employee_code) if u else ("System", None)


def _write(db: Session, *, kind: str, number: str, title: str | None, action: str, details: str | None,
           actor_id: int | None, creator: User | None, snapshot: dict | None = None) -> None:
    now = utcnow()
    local = now.astimezone(ZoneInfo(get_settings().app_timezone))
    name, code = _person(db, actor_id)
    db.add(AuditTrail(
        occurred_at=now, action_date=local.date(), action_time=local.time().replace(microsecond=0),
        record_type=kind, record_number=number, record_title=(title or "")[:300] or None, action=action[:60],
        details=(details or None) and details[:4000], done_by_name=name[:200], done_by_employee_id=code,
        created_by_name=creator.full_name if creator else None,
        created_by_employee_id=creator.employee_code if creator else None,
        created_by_company=creator.company if creator else None,
        snapshot=json.dumps(snapshot, ensure_ascii=False, default=str) if snapshot else None))


def _requester(db: Session, t: Ticket) -> User | None:
    return t.requester or (db.get(User, t.requester_id) if t.requester_id else None)


def _assigner(db: Session, t: Task) -> User | None:
    return t.assigner or (db.get(User, t.assigner_id) if t.assigner_id else None)


def _status_names(db: Session) -> dict[str, str]:
    return dict(db.execute(select(TicketStatus.code, TicketStatus.name)).all())


def ticket_change(db: Session, t: Ticket, field: str, old, new, actor_id: int | None, reason: str | None = None,
                  internal: bool = False) -> None:
    """Mirror of a ticket history entry."""
    if field == "status":
        names = _status_names(db)
        action = STATUS_ACTIONS.get(str(new), "Status changed")
        details = f"{names.get(str(old), old or '—')} → {names.get(str(new), new)}"
    elif field == "attachment":
        removed = new == "removed"
        action = "Attachment removed" if removed else "Attachment added"
        details = str(old if removed else new)
    elif field == "assignee":
        action = "Assigned" if not old else "Reassigned"
        details = f"{old} → {new}" if old else str(new)
    elif field == "created":
        action, details = "Created", None
    else:
        action = TICKET_ACTIONS.get(field, field.replace("_", " ").capitalize() + " changed")
        details = f"{old} → {new}" if old not in (None, "") else (str(new) if new is not None else None)
    if reason:
        details = f"{details or ''}{' · ' if details else ''}Reason: {reason}"
    if internal:
        details = f"[IT only] {details or ''}".strip()
    _write(db, kind="Ticket", number=t.number, title=t.subject, action=action, details=details,
           actor_id=actor_id, creator=_requester(db, t))


def ticket_comment(db: Session, t: Ticket, actor_id: int, body: str, internal: bool) -> None:
    _write(db, kind="Ticket", number=t.number, title=t.subject,
           action="Internal note added" if internal else "Reply added", details=body, actor_id=actor_id,
           creator=_requester(db, t))


def lock_event(db: Session, t: Ticket, actor_id: int, action: str, details: str) -> None:
    _write(db, kind="Ticket", number=t.number, title=t.subject, action=action, details=details,
           actor_id=actor_id, creator=_requester(db, t))


def ticket_printed(db: Session, t: Ticket, actor_id: int) -> None:
    _write(db, kind="Ticket", number=t.number, title=t.subject, action="Printed (PDF)",
           details="Ticket printed / saved as PDF", actor_id=actor_id, creator=_requester(db, t))


def _local(dt) -> str | None:
    """'05 Dec 2026, 14:58' in India time."""
    return dt.astimezone(ZoneInfo(get_settings().app_timezone)).strftime("%d %b %Y, %H:%M") if dt else None


def ticket_snapshot(db: Session, t: Ticket) -> dict:
    """Everything a ticket held, kept with its 'Deleted' row (file contents are not kept, only their names)."""
    from app.models import TicketAttachment, TicketComment
    names = _status_names(db)
    who = lambda u: f"{u.full_name} ({u.employee_code})" if u else None   # noqa: E731
    comments = db.scalars(select(TicketComment).where(TicketComment.ticket_id == t.id)
                          .order_by(TicketComment.created_at)).all()
    files = db.scalars(select(TicketAttachment).where(TicketAttachment.ticket_id == t.id)
                       .order_by(TicketAttachment.created_at)).all()
    return {
        "number": t.number, "subject": t.subject, "description": t.description, "desk": t.desk,
        "category": t.category.name if t.category else t.custom_category,
        "subcategory": t.subcategory.name if t.subcategory else None,
        "priority": f"{t.priority.code} {t.priority.name}" if t.priority else None, "status": names.get(t.status_code, t.status_code),
        "raised_by": who(t.requester), "raised_by_company": t.requester.company if t.requester else None,
        "assigned_to": who(t.assignee), "raised_on": _local(t.created_at),
        "resolved_on": _local(t.resolved_at), "closed_on": _local(t.closed_at),
        "messages": [{"by": who(c.author), "at": _local(c.created_at), "internal": c.is_internal, "text": c.body}
                     for c in comments],
        "files": [{"name": a.original_name, "size_bytes": a.size_bytes, "by": who(a.uploader), "at": _local(a.created_at)}
                  for a in files],
    }


def ticket_deleted(db: Session, t: Ticket, actor_id: int | None, why: str = "Deleted by IT") -> None:
    """Call BEFORE the ticket is removed: keeps who/when and the full contents."""
    _write(db, kind="Ticket", number=t.number, title=t.subject, action="Deleted", details=why,
           actor_id=actor_id, creator=_requester(db, t), snapshot=ticket_snapshot(db, t))


def task_event(db: Session, t: Task, kind: str, actor_id: int | None, body: str | None, progress: int | None,
               old, new) -> None:
    """Mirror of a task event."""
    action = TASK_ACTIONS.get(kind, kind.replace("_", " ").capitalize())
    parts = []
    if old not in (None, "") or new not in (None, ""):
        parts.append(f"{old} → {new}" if old not in (None, "") else str(new))
    if progress is not None:
        parts.append(f"{progress}% done")
    if body:
        parts.append(body)
    _write(db, kind="Task", number=t.number, title=t.title, action=action, details=" · ".join(parts) or None,
           actor_id=actor_id, creator=_assigner(db, t))
