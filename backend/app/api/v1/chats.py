"""💬 Chats — the ticket conversations, WhatsApp style.

Every ticket is a "chat". A ticket shows in your chat list when it has messages and you are part of it:
you raised it, it is assigned to you, you wrote in it, or you were told about a message on it (the same
people who get the bell / email / phone alert). Newest conversation first.

"Unread" comes from the same message notifications as the bell, so opening a chat also clears the bell,
and the two counts always agree. Privacy is the ticket's own: internal notes only for IT administrators.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select, update
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_db, get_principal
from app.models import Notification, Ticket, TicketAttachment, TicketComment
from app.services.access import can_work_ticket, is_requester, sees_internal, ticket_visibility_clause
from app.services.search import clean, like
from app.services.tickets import FINAL_STATUSES, get_visible_ticket

router = APIRouter(tags=["Chats"])
CHAT_EVENTS = ("comment_added", "info_requested")
PREVIEW = 120


def _unread_by_ticket(db: Session, user_id: int) -> dict[int, int]:
    rows = db.execute(select(Notification.ticket_id, func.count()).where(
        Notification.user_id == user_id, Notification.is_read.is_(False), Notification.ticket_id.isnot(None),
        Notification.event.in_(CHAT_EVENTS)).group_by(Notification.ticket_id)).all()
    return {tid: n for tid, n in rows}


def mark_chat_read(db: Session, user_id: int, ticket_id: int) -> int:
    """New messages on this ticket are seen (chat window or the ticket page)."""
    r = db.execute(update(Notification).where(
        Notification.user_id == user_id, Notification.ticket_id == ticket_id, Notification.is_read.is_(False),
        Notification.event.in_(CHAT_EVENTS)).values(is_read=True))
    db.commit()                    # always end the write — an open transaction would block the alert sender
    return r.rowcount or 0


def unread_chats(db: Session, user_id: int) -> int:
    """How many chats have new messages for me (the red number on the chat icon)."""
    return db.scalar(select(func.count(func.distinct(Notification.ticket_id))).where(
        Notification.user_id == user_id, Notification.is_read.is_(False), Notification.ticket_id.isnot(None),
        Notification.event.in_(CHAT_EVENTS))) or 0


class ChatPerson(BaseModel):
    id: int
    name: str
    code: str | None = None


class ChatLast(BaseModel):
    body: str
    at: datetime
    mine: bool
    author: str
    internal: bool
    file: str | None = None        # "image" | "pdf" | "excel" | … when the last thing sent was a file


class ChatItem(BaseModel):
    number: str
    subject: str
    desk: str
    status: str
    status_code: str
    priority: str
    requester: ChatPerson
    assignee: ChatPerson | None
    last: ChatLast
    unread: int
    closed: bool


class ChatList(BaseModel):
    items: list[ChatItem]
    unread_chats: int


def _person(u) -> ChatPerson | None:
    return ChatPerson(id=u.id, name=u.full_name, code=u.employee_code) if u else None


@router.get("/chats", response_model=ChatList)
def list_chats(q: str | None = Query(None, max_length=100), unread_only: bool = False,
               limit: int = Query(60, ge=1, le=200),
               p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    internal_ok = sees_internal(p)
    visible_msg = [TicketComment.ticket_id == Ticket.id]
    if not internal_ok:
        visible_msg.append(TicketComment.is_internal.is_(False))
    last_id = (select(func.max(TicketComment.id)).where(*visible_msg).correlate(Ticket).scalar_subquery())
    mine = or_(
        Ticket.requester_id == p.id, Ticket.assignee_id == p.id,
        Ticket.id.in_(select(Notification.ticket_id).where(Notification.user_id == p.id,
                                                           Notification.event.in_(CHAT_EVENTS),
                                                           Notification.ticket_id.isnot(None))),
        Ticket.id.in_(select(TicketComment.ticket_id).where(TicketComment.author_id == p.id)),
    )
    unread = _unread_by_ticket(db, p.id)
    att_visible = [TicketAttachment.ticket_id == Ticket.id]
    if not internal_ok:
        att_visible.append(TicketAttachment.is_internal.is_(False))
    last_att = (select(func.max(TicketAttachment.id)).where(*att_visible).correlate(Ticket).scalar_subquery())
    where = [ticket_visibility_clause(p), mine]
    if unread_only:
        where.append(Ticket.id.in_(list(unread) or [-1]))
    if q and (term := clean(q)):
        where.append(or_(like(Ticket.number, term), like(Ticket.subject, term),
                         Ticket.id.in_(select(TicketComment.ticket_id).where(like(TicketComment.body, term),
                                                                             *([] if internal_ok else [TicketComment.is_internal.is_(False)]))),
                         Ticket.id.in_(select(TicketAttachment.ticket_id).where(like(TicketAttachment.original_name, term),
                                                                                *([] if internal_ok else [TicketAttachment.is_internal.is_(False)])))))
    # newest message and newest file per ticket; the later of the two is the chat's "last message"
    msg_rows = db.execute(select(Ticket, TicketComment).join(TicketComment, TicketComment.id == last_id).where(*where)
                          .order_by(desc(TicketComment.created_at), desc(TicketComment.id)).limit(limit)).all()
    att_rows = db.execute(select(Ticket, TicketAttachment).join(TicketAttachment, TicketAttachment.id == last_att).where(*where)
                          .order_by(desc(TicketAttachment.created_at), desc(TicketAttachment.id)).limit(limit)).all()
    latest: dict[int, tuple] = {}
    for t, c in msg_rows:
        latest[t.id] = (t, c.created_at, "msg", c)
    for t, a in att_rows:
        if t.id not in latest or a.created_at > latest[t.id][1]:
            latest[t.id] = (t, a.created_at, "file", a)
    items = []
    for t, at, kind, obj in sorted(latest.values(), key=lambda x: x[1], reverse=True)[:limit]:
        if kind == "msg":
            body = " ".join((obj.body or "").split())
            last = ChatLast(body=body[:PREVIEW] + ("…" if len(body) > PREVIEW else ""), at=at, mine=obj.author_id == p.id,
                            author=obj.author.full_name if obj.author else "System", internal=obj.is_internal)
        else:
            k = file_kind(obj.original_name, obj.content_type)
            last = ChatLast(body="Photo" if k == "image" else obj.original_name, at=at, mine=obj.uploaded_by == p.id,
                            author=obj.uploader.full_name if obj.uploader else "System", internal=obj.is_internal, file=k)
        items.append(ChatItem(
            number=t.number, subject=t.subject, desk=t.desk, status=t.status.name, status_code=t.status_code,
            priority=t.priority.code, requester=_person(t.requester), assignee=_person(t.assignee), last=last,
            unread=unread.get(t.id, 0), closed=t.status_code in FINAL_STATUSES))
    return ChatList(items=items, unread_chats=unread_chats(db, p.id))


def file_kind(name: str, content_type: str | None) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if (content_type or "").startswith("image/") or ext in ("jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "heif"):
        return "image"
    return {"pdf": "pdf", "xlsx": "excel", "xls": "excel", "csv": "csv", "docx": "word", "doc": "word",
            "pptx": "ppt", "ppt": "ppt"}.get(ext, "file")


class ChatFile(BaseModel):
    id: int
    name: str
    size: int
    content_type: str
    kind: str


class ChatMessage(BaseModel):
    id: str                   # "c<comment id>" or "f<attachment id>"
    body: str
    at: datetime
    mine: bool
    internal: bool
    author: ChatPerson | None
    author_role: str          # "requester" | "it" — for the name colour in group-style chats
    file: ChatFile | None = None


class ChatThread(BaseModel):
    number: str
    subject: str
    desk: str
    status: str
    status_code: str
    priority: str
    requester: ChatPerson
    assignee: ChatPerson | None
    can_reply: bool
    can_attach: bool
    closed: bool
    messages: list[ChatMessage]


@router.get("/chats/{number}", response_model=ChatThread)
def open_chat(number: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """One conversation. Opening it marks its new messages as read (chat badge and bell)."""
    t = get_visible_ticket(db, p, number)
    stmt = select(TicketComment).where(TicketComment.ticket_id == t.id)
    if not sees_internal(p):
        stmt = stmt.where(TicketComment.is_internal.is_(False))
    msgs = db.scalars(stmt.order_by(TicketComment.created_at, TicketComment.id)).all()
    astmt = select(TicketAttachment).where(TicketAttachment.ticket_id == t.id)
    if not sees_internal(p):
        astmt = astmt.where(TicketAttachment.is_internal.is_(False))
    files = db.scalars(astmt.order_by(TicketAttachment.created_at, TicketAttachment.id)).all()
    mark_chat_read(db, p.id, t.id)
    closed = t.status_code in FINAL_STATUSES
    can_reply = not closed and (can_work_ticket(p, t) or is_requester(p, t) or p.can("ticket.comment_any")
                                or p.can("ticket.manage_all"))
    return ChatThread(
        number=t.number, subject=t.subject, desk=t.desk, status=t.status.name, status_code=t.status_code,
        priority=t.priority.code, requester=_person(t.requester), assignee=_person(t.assignee),
        can_reply=can_reply, closed=closed,
        can_attach=not closed and (can_work_ticket(p, t) or is_requester(p, t)),
        messages=sorted(
            [ChatMessage(id=f"c{m.id}", body=m.body, at=m.created_at, mine=m.author_id == p.id,
                         internal=m.is_internal, author=_person(m.author),
                         author_role="requester" if m.author_id == t.requester_id else "it") for m in msgs]
            + [ChatMessage(id=f"f{a.id}", body="", at=a.created_at, mine=a.uploaded_by == p.id, internal=a.is_internal,
                           author=_person(a.uploader), author_role="requester" if a.uploaded_by == t.requester_id else "it",
                           file=ChatFile(id=a.id, name=a.original_name, size=a.size_bytes, content_type=a.content_type,
                                         kind=file_kind(a.original_name, a.content_type))) for a in files],
            key=lambda x: (x.at, x.id)))


class ChatSend(BaseModel):
    body: str = Field(min_length=1, max_length=8000)


@router.post("/chats/{number}", response_model=ChatMessage, status_code=201)
def send(number: str, data: ChatSend, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Reply from the chat window — exactly a ticket reply (same rules, same alerts to the other side)."""
    from app.schemas.tickets import CommentIn
    from app.services import tickets as svc
    c = svc.add_comment(db, p, number, CommentIn(body=data.body.strip(), is_internal=False))
    db.commit()
    mark_chat_read(db, p.id, c.ticket_id)          # replying means you've read it
    t = c.ticket if getattr(c, "ticket", None) else db.get(Ticket, c.ticket_id)
    return ChatMessage(id=f"c{c.id}", body=c.body, at=c.created_at, mine=True, internal=False,
                       author=_person(c.author), author_role="requester" if p.id == t.requester_id else "it")


