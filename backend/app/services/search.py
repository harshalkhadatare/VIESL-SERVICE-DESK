"""Universal search: one box finds a ticket (or task) by anything written on it.

Tickets match on the number, subject, description, resolution notes, ERP details (reference no., error message,
module, transaction, branch, steps, expected/actual result, business impact), the chat messages, the attachment
file names, the requester / assignee (name, employee ID, email, company), department, location, category and
support group. Internal notes, internal files and the root cause are searched only for IT administrators —
the same people who can read them (services.access.sees_internal).

Tasks match on the number, title, category, people, and — only on tasks you may open — the description,
messages/updates and file names.

Every search is still limited by the normal visibility rules: this only decides *which of the tickets you may
see* match the words.
"""
from __future__ import annotations

import re

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.models import (Category, Department, Location, Subcategory, SupportGroup, Ticket, TicketAttachment,
                        TicketComment, TicketErpDetail, User)
from app.services.access import sees_internal

MAX_TERM = 100


def clean(q: str | None) -> str:
    return re.sub(r"\s+", " ", (q or "").strip())[:MAX_TERM]


def _esc(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def like(col, term: str):
    """Case-insensitive 'contains', with % and _ in the user's words taken literally."""
    return col.ilike(f"%{_esc(term)}%", escape="\\")


def _people(term: str):
    return select(User.id).where(or_(like(User.full_name, term), like(User.employee_code, term),
                                     like(User.email, term), like(User.company, term)))


# ------------------------------------------------------------------ tickets
def ticket_match(p: Principal, term: str):
    """SQL condition: the ticket contains `term` somewhere this person is allowed to read."""
    internal_ok = sees_internal(p)
    people = _people(term)
    com = [TicketComment.ticket_id == Ticket.id, like(TicketComment.body, term)]
    att = [TicketAttachment.ticket_id == Ticket.id, like(TicketAttachment.original_name, term)]
    if not internal_ok:
        com.append(TicketComment.is_internal.is_(False))
        att.append(TicketAttachment.is_internal.is_(False))
    erp = TicketErpDetail
    conds = [
        like(Ticket.number, term), like(Ticket.subject, term), like(Ticket.description, term),
        like(Ticket.resolution_notes, term), like(Ticket.custom_category, term),
        Ticket.requester_id.in_(people), Ticket.assignee_id.in_(people),
        Ticket.department_id.in_(select(Department.id).where(like(Department.name, term))),
        Ticket.location_id.in_(select(Location.id).where(like(Location.name, term))),
        Ticket.category_id.in_(select(Category.id).where(like(Category.name, term))),
        Ticket.subcategory_id.in_(select(Subcategory.id).where(like(Subcategory.name, term))),
        Ticket.support_group_id.in_(select(SupportGroup.id).where(like(SupportGroup.name, term))),
        exists().where(*com),
        exists().where(*att),
        exists().where(erp.ticket_id == Ticket.id, or_(
            like(erp.reference_no, term), like(erp.error_message, term), like(erp.erp_module, term),
            like(erp.transaction_type, term), like(erp.company_branch, term), like(erp.steps_to_reproduce, term),
            like(erp.expected_result, term), like(erp.actual_result, term), like(erp.business_impact, term))),
    ]
    if internal_ok:
        conds.append(like(Ticket.root_cause, term))
    return or_(*conds)


def _snippet(text: str | None, term: str, width: int = 90) -> str | None:
    """A short piece of `text` around the first match, for showing *why* a result matched."""
    if not text:
        return None
    flat = re.sub(r"\s+", " ", text)
    i = flat.lower().find(term.lower())
    if i < 0:
        return None
    start = max(0, i - width // 3)
    end = min(len(flat), i + len(term) + width)
    return ("…" if start else "") + flat[start:end].strip() + ("…" if end < len(flat) else "")


def ticket_hit(db: Session, p: Principal, t: Ticket, term: str) -> dict:
    """Where the words were found on this ticket: {"where": "Description", "text": "…LSEXW2627005702…"}."""
    low = term.lower()

    def has(v):
        return bool(v) and low in v.lower()

    if has(t.number) or has(t.subject):
        return {"where": None, "text": None}
    for label, val in (("Description", t.description), ("Resolution", t.resolution_notes),
                       ("Root cause", t.root_cause if sees_internal(p) else None)):
        if has(val):
            return {"where": label, "text": _snippet(val, term)}
    erp = db.get(TicketErpDetail, t.id)
    if erp:
        for label, val in (("ERP reference", erp.reference_no), ("Error message", erp.error_message),
                           ("Steps", erp.steps_to_reproduce), ("Expected", erp.expected_result),
                           ("Actual", erp.actual_result), ("Business impact", erp.business_impact),
                           ("ERP module", erp.erp_module), ("Transaction", erp.transaction_type),
                           ("Branch", erp.company_branch)):
            if has(val):
                return {"where": label, "text": _snippet(val, term)}
    inner = sees_internal(p)
    c = db.scalars(select(TicketComment).where(TicketComment.ticket_id == t.id, like(TicketComment.body, term),
                                               *([] if inner else [TicketComment.is_internal.is_(False)]))
                   .order_by(TicketComment.id.desc()).limit(1)).first()
    if c:
        return {"where": "Internal note" if c.is_internal else "Message", "text": _snippet(c.body, term)}
    a = db.scalars(select(TicketAttachment).where(TicketAttachment.ticket_id == t.id,
                                                  like(TicketAttachment.original_name, term),
                                                  *([] if inner else [TicketAttachment.is_internal.is_(False)]))
                   .limit(1)).first()
    if a:
        return {"where": "Attachment", "text": a.original_name}
    for label, u in (("Requester", t.requester), ("Assigned to", t.assignee)):
        if u and (has(u.full_name) or has(u.employee_code) or has(u.email) or has(u.company)):
            return {"where": label, "text": f"{u.full_name} ({u.employee_code})" if u.employee_code else u.full_name}
    for label, obj in (("Department", t.department), ("Location", t.location), ("Category", t.category),
                       ("Subcategory", t.subcategory), ("Support group", t.support_group)):
        if obj is not None and has(obj.name):
            return {"where": label, "text": obj.name}
    return {"where": None, "text": None}


# ------------------------------------------------------------------ tasks
def task_match(p: Principal, term: str):
    from app.models.task import Task, TaskAssignee, TaskAttachment, TaskEvent
    from app.services.tasks import scope_clause
    people = _people(term)
    return or_(
        like(Task.title, term), like(Task.number, term), like(Task.category, term),
        Task.assigner_id.in_(people),
        exists().where(TaskAssignee.task_id == Task.id, TaskAssignee.user_id.in_(people)),
        # the private parts only on tasks you may open
        and_(scope_clause(p), or_(
            like(Task.description, term),
            exists().where(TaskEvent.task_id == Task.id, like(TaskEvent.body, term)),
            exists().where(TaskAttachment.task_id == Task.id, like(TaskAttachment.original_name, term)))),
    )


def task_hit(db: Session, t, term: str) -> dict:
    from app.models.task import TaskAttachment, TaskEvent
    low = term.lower()
    if low in (t.number or "").lower() or low in (t.title or "").lower():
        return {"where": None, "text": None}
    if t.description and low in t.description.lower():
        return {"where": "Description", "text": _snippet(t.description, term)}
    e = db.scalars(select(TaskEvent).where(TaskEvent.task_id == t.id, like(TaskEvent.body, term))
                   .order_by(TaskEvent.id.desc()).limit(1)).first()
    if e:
        return {"where": "Update", "text": _snippet(e.body, term)}
    a = db.scalars(select(TaskAttachment).where(TaskAttachment.task_id == t.id,
                                                like(TaskAttachment.original_name, term)).limit(1)).first()
    if a:
        return {"where": "Attachment", "text": a.original_name}
    return {"where": None, "text": None}
