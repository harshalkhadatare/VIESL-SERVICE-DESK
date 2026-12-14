"""Live updates without reloading the page.

Open pages ask every few seconds "has anything changed?" with one small request. Each answer is a short
"stamp" per thing being watched; the browser compares it with the previous one and only then loads the
full data. Nothing here returns ticket or task content, and stamps only cover what the person may see.
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_db, get_principal
from app.models import (Notification, Task, TaskAttachment, TaskEvent, Ticket, TicketAttachment, TicketComment,
                        TicketHistory)
from app.services.access import sees_internal, ticket_visibility_clause

router = APIRouter(tags=["Live updates"])


def _ts(v) -> str:
    return v.isoformat() if v is not None else "-"


def _ticket_stamp(db: Session, p: Principal, number: str) -> str | None:
    t = db.scalar(select(Ticket).where(Ticket.number == number, ticket_visibility_clause(p)))
    if t is None:
        return None
    internal = sees_internal(p)
    c = select(func.max(TicketComment.id)).where(TicketComment.ticket_id == t.id)
    a = select(func.count(), func.max(TicketAttachment.id)).where(TicketAttachment.ticket_id == t.id)
    if not internal:   # an internal note must not even hint that something happened
        c = c.where(TicketComment.is_internal.is_(False))
        a = a.where(TicketAttachment.is_internal.is_(False))
    h = select(func.max(TicketHistory.id)).where(TicketHistory.ticket_id == t.id)
    files = db.execute(a).one()
    return f"{t.version}.{db.scalar(c) or 0}.{files[0]}.{files[1] or 0}.{db.scalar(h) or 0}"


def _task_stamp(db: Session, p: Principal, number: str) -> str | None:
    from app.services.tasks import can_read
    t = db.scalar(select(Task).where(Task.number == number))
    if t is None or not can_read(p, t):
        return None
    ev = db.scalar(select(func.max(TaskEvent.id)).where(TaskEvent.task_id == t.id))
    files = db.execute(select(func.count(), func.max(TaskAttachment.id)).where(TaskAttachment.task_id == t.id)).one()
    return f"{_ts(t.updated_at)}.{ev or 0}.{files[0]}.{files[1] or 0}"


def _tickets_stamp(db: Session, p: Principal) -> str:
    n, last, top = db.execute(select(func.count(), func.max(Ticket.updated_at), func.max(Ticket.id))
                              .where(ticket_visibility_clause(p))).one()
    return f"{n}.{_ts(last)}.{top or 0}"


def _tasks_stamp(db: Session, p: Principal) -> str:
    from app.services.tasks import scope_clause
    n, last, top = db.execute(select(func.count(), func.max(Task.updated_at), func.max(Task.id))
                              .where(scope_clause(p))).one()
    ev = db.scalar(select(func.max(TaskEvent.id)).join(Task, Task.id == TaskEvent.task_id).where(scope_clause(p)))
    return f"{n}.{_ts(last)}.{top or 0}.{ev or 0}"


@router.get("/live")
def live(ticket: str | None = Query(None, max_length=40), task: str | None = Query(None, max_length=40),
         tickets: bool = False, tasks: bool = False,
         p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Stamps for what the open page shows, plus the unread notification counts for the bell."""
    total, task_n = db.execute(
        select(func.count(), func.sum(case((Notification.task_id.isnot(None), 1), else_=0)))
        .where(Notification.user_id == p.id, Notification.is_read.is_(False))).one()
    from app.api.v1.chats import unread_chats
    out = {"unread": {"desk": int(total or 0) - int(task_n or 0), "tasks": int(task_n or 0)},
           "chats": unread_chats(db, p.id)}       # red number on the 💬 chat icon
    if ticket:
        out["ticket"] = _ticket_stamp(db, p, ticket)
    if task and p.can("task.use"):
        out["task"] = _task_stamp(db, p, task)
    if tickets:
        out["tickets"] = _tickets_stamp(db, p)
    if tasks and p.can("task.use"):
        out["tasks"] = _tasks_stamp(db, p)
    return out
