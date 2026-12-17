"""Notifications, knowledge base (read + search), users/roles admin and audit log."""
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require
from app.core.database import get_db
from app.core.errors import BusinessRuleError, Forbidden, NotFound
from app.core.config import get_settings
from app.models import (
    AuditLog, Category, KnowledgeArticle, Notification, RefreshToken, Role, Ticket, User, UserRole, utcnow,
)
from app.schemas.common import Page, StrictIn
from app.services.audit import audit_p

router = APIRouter()


# ------------------------------------------------------------------ notifications
class NotificationOut(BaseModel):
    id: int
    event: str
    title: str
    body: str | None
    link: str | None
    is_read: bool
    created_at: datetime
    ticket_number: str | None = None
    ticket_subject: str | None = None
    ticket_status: str | None = None
    assignee_name: str | None = None      # current assigned IT administrator (tickets) / people on the task
    email_status: str = "none"
    area: str = "desk"                    # "desk" = IT ticket, "tasks" = Task management
    starred: bool | None = None           # the ticket is starred by me (None: not about a ticket)


def _notif_out(n: Notification, t: Ticket | None, task=None) -> NotificationOut:
    if task is not None:
        from app.services.tasks import STATUS_NAME
        return NotificationOut(
            id=n.id, event=n.event, title=n.title, body=n.body, link=n.link, is_read=n.is_read,
            created_at=n.created_at, email_status=n.email_status, area="tasks",
            ticket_number=task.number, ticket_subject=task.title, ticket_status=STATUS_NAME[task.status],
            assignee_name=", ".join(u.full_name for u in task.assignees))
    return NotificationOut(
        id=n.id, event=n.event, title=n.title, body=n.body, link=n.link, is_read=n.is_read,
        created_at=n.created_at, email_status=n.email_status,
        ticket_number=t.number if t else None, ticket_subject=t.subject if t else None,
        ticket_status=t.status.name if t else None,
        assignee_name=t.assignee.label if t and t.assignee else None)


NOTIF_KINDS = {
    "messages": ("comment_added", "info_requested", "task_update"),
    "updates": ("ticket_created", "ticket_assigned", "status_changed", "ticket_resolved", "ticket_reopened", "ticket_closed",
                "ticket_deleted",
                "task_assigned", "task_submitted", "task_completed", "task_returned", "task_extension"),
    "alerts": ("sla_warning", "sla_breached", "task_due_soon", "task_overdue", "backdate_lock_ending", "backdate_lock_due"),
}


def _area(stmt, area: str | None):
    """Task management shows only task notifications; the IT desk shows only ticket ones."""
    if area == "tasks":
        return stmt.where(Notification.task_id.isnot(None))
    if area == "desk":
        return stmt.where(Notification.task_id.is_(None))
    return stmt


@router.get("/notifications", response_model=Page[NotificationOut], tags=["Notifications"])
def notifications(unread_only: bool = False, kind: str | None = Query(None, pattern="^(messages|updates|alerts)$"),
                  area: str | None = Query(None, pattern="^(tasks|desk)$"),
                  starred_only: bool = False, ticket: str | None = Query(None, max_length=40),
                  page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                  p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    stmt = _area(select(Notification).where(Notification.user_id == p.id), area)
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    if kind:
        stmt = stmt.where(Notification.event.in_(NOTIF_KINDS[kind]))
    from app.models import TicketUserFlag
    my_stars = select(TicketUserFlag.ticket_id).where(TicketUserFlag.user_id == p.id, TicketUserFlag.starred.is_(True))
    if starred_only:
        stmt = stmt.where(Notification.ticket_id.in_(my_stars))
    if ticket:
        stmt = stmt.where(Notification.ticket_id.in_(select(Ticket.id).where(Ticket.number == ticket)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    tids = {n.ticket_id for n in rows if n.ticket_id}
    tickets = {t.id: t for t in db.scalars(select(Ticket).where(Ticket.id.in_(tids)))} if tids else {}
    from app.models.task import Task
    kids = {n.task_id for n in rows if n.task_id}
    tasks = {t.id: t for t in db.scalars(select(Task).where(Task.id.in_(kids)))} if kids else {}
    starred = set(db.scalars(my_stars.where(TicketUserFlag.ticket_id.in_(tids)))) if tids else set()
    items = []
    for n in rows:
        o = _notif_out(n, tickets.get(n.ticket_id), tasks.get(n.task_id))
        if n.ticket_id and n.ticket_id in tickets:
            o.starred = n.ticket_id in starred
        items.append(o)
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.get("/notifications/unread-count", tags=["Notifications"])
def unread_count(area: str | None = Query(None, pattern="^(tasks|desk)$"), p: Principal = Depends(get_principal),
                 db: Session = Depends(get_db)):
    stmt = _area(select(func.count()).select_from(Notification)
                 .where(Notification.user_id == p.id, Notification.is_read.is_(False)), area)
    return {"count": db.scalar(stmt)}


@router.post("/notifications/{nid}/read", status_code=204, tags=["Notifications"])
def mark_read(nid: int, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    n = db.scalar(select(Notification).where(Notification.id == nid, Notification.user_id == p.id))
    if not n:
        raise NotFound("Notification not found.")
    n.is_read = True
    db.commit()
    return Response(status_code=204)


@router.post("/notifications/{nid}/unread", status_code=204, tags=["Notifications"])
def mark_unread(nid: int, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    n = db.scalar(select(Notification).where(Notification.id == nid, Notification.user_id == p.id))
    if not n:
        raise NotFound("Notification not found.")
    n.is_read = False
    db.commit()
    return Response(status_code=204)


@router.post("/notifications/read-ticket/{number}", tags=["Notifications"])
def mark_ticket_read(number: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Mark all of my notifications about one ticket as read (the button on the ticket page)."""
    from sqlalchemy import update
    r = db.execute(update(Notification).where(
        Notification.user_id == p.id, Notification.is_read.is_(False),
        Notification.ticket_id.in_(select(Ticket.id).where(Ticket.number == number))).values(is_read=True))
    db.commit()
    return {"marked": r.rowcount or 0}


@router.post("/notifications/read-all", status_code=204, tags=["Notifications"])
def mark_all(area: str | None = Query(None, pattern="^(tasks|desk)$"), p: Principal = Depends(get_principal),
             db: Session = Depends(get_db)):
    w = [Notification.user_id == p.id, Notification.is_read.is_(False)]
    if area == "tasks":
        w.append(Notification.task_id.isnot(None))
    elif area == "desk":
        w.append(Notification.task_id.is_(None))
    db.execute(update(Notification).where(*w).values(is_read=True))
    db.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ knowledge base
class ArticleListOut(BaseModel):
    id: int
    title: str
    category: str | None
    keywords: str | None
    updated_at: datetime
    view_count: int


class ArticleOut(ArticleListOut):
    problem: str
    solution: str
    author: str
    version: int
    published_at: datetime | None


def _kb_visible(p: Principal):
    if p.can("kb.manage"):
        return KnowledgeArticle.status != "retired"
    return KnowledgeArticle.status == "published"


@router.get("/kb/articles", response_model=list[ArticleListOut], tags=["Knowledge base"])
def kb_search(q: str | None = Query(None, max_length=100), category_id: int | None = None,
              limit: int = Query(20, ge=1, le=50), p: Principal = Depends(require("kb.view")),
              db: Session = Depends(get_db)):
    stmt = select(KnowledgeArticle, Category.name).outerjoin(Category, Category.id == KnowledgeArticle.category_id) \
        .where(_kb_visible(p))
    if category_id:
        stmt = stmt.where(KnowledgeArticle.category_id == category_id)
    rows = db.execute(stmt.order_by(KnowledgeArticle.view_count.desc())).all()
    if q:
        words = [w for w in q.lower().split() if len(w) > 2][:8]

        def score(a: KnowledgeArticle) -> int:
            hay_t, hay_k = a.title.lower(), (a.keywords or "").lower()
            return sum(3 * (w in hay_t) + 2 * (w in hay_k) + (w in a.problem.lower()) for w in words)
        scored = [(score(a), a, c) for a, c in rows]
        rows = [(a, c) for s, a, c in sorted(scored, key=lambda x: -x[0]) if s > 0]
    return [ArticleListOut(id=a.id, title=a.title, category=c, keywords=a.keywords, updated_at=a.updated_at,
                           view_count=a.view_count) for a, c in rows[:limit]]


@router.get("/kb/articles/{aid}", response_model=ArticleOut, tags=["Knowledge base"])
def kb_article(aid: int, p: Principal = Depends(require("kb.view")), db: Session = Depends(get_db)):
    a = db.scalar(select(KnowledgeArticle).where(KnowledgeArticle.id == aid, _kb_visible(p)))
    if not a:
        raise NotFound("Article not found.")
    a.view_count += 1
    db.commit()
    cat = db.get(Category, a.category_id) if a.category_id else None
    return ArticleOut(id=a.id, title=a.title, category=cat.name if cat else None, keywords=a.keywords,
                      updated_at=a.updated_at, view_count=a.view_count, problem=a.problem, solution=a.solution,
                      author=a.author.full_name, version=a.version, published_at=a.published_at)


# ------------------------------------------------------------------ admin: users & roles
class UserAdminOut(BaseModel):
    id: int
    employee_code: str
    full_name: str
    email: str
    has_email: bool = True
    department_id: int | None = None
    job_title: str | None = None
    phone: str | None = None
    company: str | None = None
    desk: str | None = None
    department: str | None
    department_category: str | None = None
    location: str | None
    is_active: bool
    is_demo: bool
    roles: list[str]
    last_login_at: datetime | None
    locked: bool


class RolesIn(StrictIn):
    roles: list[str] = Field(min_length=1, max_length=5)


class ActiveIn(StrictIn):
    is_active: bool


def _user_out(u: User) -> UserAdminOut:
    from app.services.user_import import is_placeholder
    return UserAdminOut(id=u.id, employee_code=u.employee_code, full_name=u.full_name, email=u.email,
                        has_email=not is_placeholder(u.email), department_id=u.department_id,
                        job_title=u.job_title, phone=u.phone, company=u.company, desk=u.desk,
                        department=u.department.name if u.department else None,
                        department_category=u.department.category if u.department else None,
                        location=u.location.name if u.location else None, is_active=u.is_active,
                        is_demo=u.is_demo, roles=sorted(u.role_codes), last_login_at=u.last_login_at,
                        locked=bool(u.locked_until and u.locked_until > utcnow()))


@router.get("/admin/roles", tags=["Administration"])
def list_roles(p: Principal = Depends(require("user.manage")), db: Session = Depends(get_db)):
    from app.seed import ROLE_ORDER
    rank = {c: i for i, c in enumerate(ROLE_ORDER)}
    rows = sorted(db.scalars(select(Role)), key=lambda r: (rank.get(r.code, 99), r.id))   # highest authority first
    return [{"code": r.code, "name": r.name, "description": r.description,
             "permissions": sorted(x.code for x in r.permissions)} for r in rows]


@router.get("/admin/users", response_model=Page[UserAdminOut], tags=["Administration"])
def list_users(q: str | None = Query(None, max_length=100), company: str | None = Query(None, max_length=60),
               page: int = Query(1, ge=1),
               page_size: int = Query(25, ge=1, le=100), p: Principal = Depends(require("user.manage")),
               db: Session = Depends(get_db)):
    stmt = select(User)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(User.full_name.ilike(like), User.email.ilike(like), User.employee_code.ilike(like)))
    if company == "none":
        stmt = stmt.where(User.company.is_(None))
    elif company:
        stmt = stmt.where(User.company == company)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    from sqlalchemy.orm import selectinload
    rows = db.scalars(stmt.options(selectinload(User.roles)).order_by(User.full_name)
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=[_user_out(u) for u in rows], total=total, page=page, page_size=page_size)


class UserCreateIn(StrictIn):
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr | None = None          # optional: people without a company mailbox sign in with their ID
    employee_code: str = Field(min_length=1, max_length=30)
    department_id: int | None = None
    job_title: str | None = Field(None, max_length=120)
    phone: str | None = Field(None, max_length=30)
    company: str | None = Field(None, max_length=60)
    role: str = Field(pattern="^(employee|it_admin)$")
    password: str = Field(min_length=1, max_length=200)
    desk: str | None = Field(None, pattern="^(it|erp)$")   # IT administrators: IT or ERP-IT department


@router.post("/admin/users", response_model=UserAdminOut, status_code=201, tags=["Administration"])
def create_user(data: UserCreateIn, p: Principal = Depends(require("user.manage")), db: Session = Depends(get_db)):
    from app.core.security import set_user_password, validate_password_strength
    from app.models import Department
    code = data.employee_code.strip()
    if data.email:
        email = data.email.lower()          # the same email may be used by several users
    else:
        email = _unique_placeholder(db, code)
    if db.scalar(select(User.id).where(func.upper(User.employee_code) == code.upper())):
        raise BusinessRuleError("This employee code is already used.", details=[{"field": "employee_code"}])
    if data.department_id and not db.get(Department, data.department_id):
        raise BusinessRuleError("Select a valid department.", details=[{"field": "department_id"}])
    company = _company(data.company)
    problems = validate_password_strength(data.password)
    if problems:
        raise BusinessRuleError("Password must contain " + ", ".join(problems) + ".", details=[{"field": "password"}])
    role = db.scalar(select(Role).where(Role.code == data.role))
    u = User(full_name=data.full_name.strip(), email=email, employee_code=data.employee_code.strip(),
             department_id=data.department_id, job_title=data.job_title, phone=data.phone, company=company,
             timezone=get_settings().app_timezone,
             desk=(data.desk or "it") if data.role == "it_admin" else None)
    set_user_password(u, data.password)
    db.add(u)
    db.flush()
    db.add(UserRole(user_id=u.id, role_id=role.id, granted_by=p.id))
    audit_p(db, p, "admin.user_create", entity_type="user", entity_id=u.id, detail={"email": email, "role": data.role})
    db.commit()
    db.refresh(u)
    return _user_out(u)


def _company(value: str | None) -> str | None:
    from app.core.companies import normalize_company
    try:
        return normalize_company(value)
    except ValueError as e:
        raise BusinessRuleError(str(e), details=[{"field": "company"}]) from None


def _unique_placeholder(db: Session, code: str) -> str:
    from app.services.user_import import placeholder_email
    base = placeholder_email(code)
    email, n = base, 1
    while db.scalar(select(User.id).where(User.email == email)):
        n += 1
        local, dom = base.split("@")
        email = f"{local}-{n}@{dom}"
    return email


@router.get("/admin/users/{uid}/delete-preview", tags=["Administration"])
def user_delete_preview(uid: int, p: Principal = Depends(require("user.manage")), db: Session = Depends(get_db)):
    """What a permanent delete would remove — shown in the confirmation dialog."""
    from app.services.user_delete import delete_preview
    u = db.get(User, uid)
    if not u:
        raise NotFound("User not found.")
    return {"user": u.label, **delete_preview(db, u)}


@router.delete("/admin/users/{uid}", tags=["Administration"])
def user_delete(uid: int, p: Principal = Depends(require("user.manage")), db: Session = Depends(get_db)):
    """Permanently delete a user, the tickets they raised and their comments/files. Cannot be undone."""
    from app.api.deps import forget_access
    from app.services.user_delete import delete_user
    out = delete_user(db, p, uid)
    forget_access(uid)
    return {"deleted": True, **out}


class ResetPasswordIn(StrictIn):
    password: str = Field(min_length=1, max_length=200)


@router.get("/admin/users/template.xlsx", tags=["Administration"])
def users_template(p: Principal = Depends(require("user.manage")), db: Session = Depends(get_db)):
    """Excel template for bulk upload, with the current department list as dropdowns."""
    from app.core.config import get_settings
    from app.services.user_template import build_user_template
    data = build_user_template(db, get_settings().company_name)
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="Users_Upload_Template.xlsx"',
                             "Cache-Control": "no-store"})


@router.post("/uploads/chunk", status_code=204, tags=["Attachments"])
async def upload_chunk(upload_id: str = Form(..., pattern="^[0-9a-f]{32}$"), index: int = Form(..., ge=0, le=40),
                       part: UploadFile = File(...), p: Principal = Depends(get_principal),
                       db: Session = Depends(get_db)):
    """One piece (max 3 MB) of a bigger file. The browser sends the pieces in order, then attaches the file with
    upload_id instead of the file itself. Pieces belong to the person who sent them."""
    from datetime import timedelta

    from sqlalchemy import delete

    from app.models import UploadChunk
    from app.services.attachments import CHUNK_BYTES
    limit = get_settings().max_upload_mb * 1024 * 1024
    if index * CHUNK_BYTES >= limit:
        raise BusinessRuleError(f"File exceeds the {get_settings().max_upload_mb} MB limit.")
    data = await part.read(CHUNK_BYTES + 1)
    if not data or len(data) > CHUNK_BYTES:
        raise BusinessRuleError("Invalid file piece.")
    owner = db.scalar(select(UploadChunk.user_id).where(UploadChunk.upload_id == upload_id).limit(1))
    if owner is not None and owner != p.id:
        raise Forbidden("This upload belongs to someone else.")
    db.execute(delete(UploadChunk).where(UploadChunk.created_at < utcnow() - timedelta(days=1)))   # abandoned
    db.execute(delete(UploadChunk).where(UploadChunk.upload_id == upload_id, UploadChunk.idx == index))
    db.add(UploadChunk(upload_id=upload_id, user_id=p.id, idx=index, data=data))
    db.commit()
    return Response(status_code=204)


@router.get("/admin/users/export.xlsx", tags=["Administration"])
def users_export(p: Principal = Depends(require("user.manage")), db: Session = Depends(get_db)):
    """Every user in the upload-template format, with a SYSTEM_ID column: edit it and import it back to update people."""
    from datetime import datetime

    from app.core.config import get_settings
    from app.services.user_template import build_user_template
    from sqlalchemy.orm import selectinload
    users = db.scalars(select(User).options(selectinload(User.roles)).order_by(User.full_name, User.id)).all()
    data = build_user_template(db, get_settings().company_name, users=users)
    audit_p(db, p, "admin.users_export", detail={"users": len(users)})
    db.commit()
    name = f"Users_{datetime.now().strftime('%Y-%m-%d')}.xlsx"
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.post("/admin/users/import", tags=["Administration"])
async def import_users(file: UploadFile = File(...), default_password: str = Form(..., min_length=1, max_length=200),
                       default_role: str = Form("employee", pattern="^(employee|it_admin)$"),
                       update_existing: bool = Form(False), dry_run: bool = Form(True),
                       p: Principal = Depends(require("user.manage")), db: Session = Depends(get_db)):
    """Bulk-create employees from Excel/CSV. Call with dry_run=true to preview, then dry_run=false to import."""
    from app.services.user_import import import_users as run_import
    content = await file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise BusinessRuleError("File is larger than 5 MB.")
    try:
        res = run_import(db, file.filename or "", content, default_password, default_role, update_existing,
                         dry_run, p.id)
        if dry_run:
            db.rollback()
        else:
            from app.api.deps import forget_access
            for uid, ch in res.changes:
                audit_p(db, p, "admin.user_update", entity_type="user", entity_id=uid,
                        detail={"source": "excel", **{k: {"from": v[0], "to": v[1]} for k, v in ch.items()}})
                forget_access(uid)
            audit_p(db, p, "admin.users_import", detail={"file": (file.filename or "")[:100], "created": res.created,
                                                          "updated": res.updated, "unchanged": res.unchanged,
                                                          "skipped": res.skipped_existing, "errors": len(res.errors)})
            db.commit()
    except Exception:
        db.rollback()
        raise
    return {"dry_run": dry_run, "total_rows": res.total_rows, "created": res.created, "updated": res.updated,
            "unchanged": res.unchanged, "round_trip": res.round_trip, "skipped_existing": res.skipped_existing, "errors": res.errors[:200], "error_count": len(res.errors),
            "preview": res.preview, "columns": res.columns}


class UserUpdateIn(StrictIn):
    full_name: str | None = Field(None, min_length=2, max_length=150)
    email: EmailStr | None = None
    employee_code: str | None = Field(None, min_length=1, max_length=30)
    department_id: int | None = None
    job_title: str | None = Field(None, max_length=120)
    phone: str | None = Field(None, max_length=30)
    company: str | None = Field(None, max_length=60)
    desk: str | None = Field(None, pattern="^(it|erp)$")


@router.patch("/admin/users/{uid}", response_model=UserAdminOut, tags=["Administration"])
def update_user(uid: int, data: UserUpdateIn, p: Principal = Depends(require("user.manage")),
                db: Session = Depends(get_db)):
    from app.models import Department
    u = db.get(User, uid)
    if not u:
        raise NotFound("User not found.")
    fields = data.model_dump(exclude_unset=True)
    if "email" in fields and not fields["email"]:
        from app.services.user_import import is_placeholder
        if not is_placeholder(u.email):
            u.email = _unique_placeholder(db, fields.get("employee_code") or u.employee_code)
    elif "email" in fields:
        u.email = fields["email"].lower()   # shared emails are allowed
    if "employee_code" in fields and fields["employee_code"]:
        code = fields["employee_code"].strip()
        if db.scalar(select(User.id).where(func.upper(User.employee_code) == code.upper(), User.id != uid)):
            raise BusinessRuleError("Another user already has this employee ID.", details=[{"field": "employee_code"}])
        u.employee_code = code
    if fields.get("full_name"):
        u.full_name = " ".join(fields["full_name"].split())
    if "department_id" in fields:
        if fields["department_id"] and not db.get(Department, fields["department_id"]):
            raise BusinessRuleError("Select a valid department.", details=[{"field": "department_id"}])
        u.department_id = fields["department_id"]
    if "desk" in fields:
        u.desk = fields["desk"]
    if "company" in fields:
        u.company = _company(fields["company"])
    for k in ("job_title", "phone"):
        if k in fields:
            setattr(u, k, (fields[k] or "").strip() or None)
    audit_p(db, p, "admin.user_update", entity_type="user", entity_id=u.id,
            detail={k: v for k, v in fields.items()})
    db.commit()
    db.refresh(u)
    return _user_out(u)


@router.post("/admin/users/{uid}/password", response_model=UserAdminOut, tags=["Administration"])
def reset_password(uid: int, data: ResetPasswordIn, p: Principal = Depends(require("user.manage")),
                   db: Session = Depends(get_db)):
    """IT administrator sets a new password for a user and unlocks the account."""
    from app.core.security import set_user_password
    u = db.get(User, uid)
    if not u:
        raise NotFound("User not found.")
    set_user_password(u, data.password)
    u.failed_logins, u.locked_until = 0, None
    db.execute(update(RefreshToken).where(RefreshToken.user_id == u.id, RefreshToken.revoked_at.is_(None))
               .values(revoked_at=utcnow()))
    audit_p(db, p, "admin.password_reset", entity_type="user", entity_id=u.id)  # never log the password
    db.commit()
    return _user_out(u)


@router.put("/admin/users/{uid}/roles", response_model=UserAdminOut, tags=["Administration"])
def set_roles(uid: int, data: RolesIn, p: Principal = Depends(require("user.manage")),
              db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if not u:
        raise NotFound("User not found.")
    roles = db.scalars(select(Role).where(Role.code.in_(set(data.roles)))).all()
    if len(roles) != len(set(data.roles)):
        raise BusinessRuleError("Unknown role code.")
    if u.id == p.id and "it_admin" not in {r.code for r in roles}:
        raise BusinessRuleError("You cannot remove your own administrator role.")
    before = sorted(u.role_codes)
    db.execute(UserRole.__table__.delete().where(UserRole.user_id == u.id))
    for r in roles:
        db.add(UserRole(user_id=u.id, role_id=r.id, granted_by=p.id))
    # Force re-login so new permissions apply everywhere promptly
    db.execute(update(RefreshToken).where(RefreshToken.user_id == u.id, RefreshToken.revoked_at.is_(None))
               .values(revoked_at=utcnow()))
    from app.api.deps import forget_access
    forget_access(u.id)
    audit_p(db, p, "admin.roles_change", entity_type="user", entity_id=u.id,
            detail={"before": before, "after": sorted(r.code for r in roles)})
    db.commit()
    db.refresh(u)
    db.expire(u, ["roles"])
    return _user_out(u)


@router.patch("/admin/users/{uid}/active", response_model=UserAdminOut, tags=["Administration"])
def set_active(uid: int, data: ActiveIn, p: Principal = Depends(require("user.manage")),
               db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if not u:
        raise NotFound("User not found.")
    if u.id == p.id and not data.is_active:
        raise BusinessRuleError("You cannot deactivate your own account.")
    u.is_active = data.is_active
    if not data.is_active:
        db.execute(update(RefreshToken).where(RefreshToken.user_id == u.id, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=utcnow()))
    else:
        u.locked_until, u.failed_logins = None, 0
    from app.api.deps import forget_access
    forget_access(u.id)
    audit_p(db, p, "admin.user_active", entity_type="user", entity_id=u.id, detail={"is_active": data.is_active})
    db.commit()
    return _user_out(u)


# ------------------------------------------------------------------ audit log
class AuditOut(BaseModel):
    id: int
    created_at: datetime
    actor_label: str | None
    action: str
    entity_type: str | None
    entity_id: str | None
    detail: str | None
    ip_address: str | None
    device: str | None = None
    outcome: str


@router.get("/audit-logs", response_model=Page[AuditOut], tags=["Audit"])
def audit_logs(action: str | None = Query(None, max_length=60), actor: str | None = Query(None, max_length=100),
               entity_id: str | None = Query(None, max_length=40),
               ip: str | None = Query(None, max_length=45), page: int = Query(1, ge=1),
               page_size: int = Query(50, ge=1, le=200), p: Principal = Depends(require("audit.view")),
               db: Session = Depends(get_db)):
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"{action}%"))
    if actor:
        stmt = stmt.where(AuditLog.actor_label.ilike(f"%{actor}%"))
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if ip:
        stmt = stmt.where(AuditLog.ip_address == ip)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=[AuditOut.model_validate(r, from_attributes=True) for r in rows], total=total, page=page,
                page_size=page_size)


# ------------------------------------------------------------------ admin: email
class EmailStatusOut(BaseModel):
    enabled: bool
    configured: bool
    smtp_host: str
    smtp_port: int
    security: str
    from_address: str
    from_name: str
    portal_url: str
    sent_last_7_days: int
    pending: int
    failed: int
    last_error: str | None


@router.get("/admin/email", response_model=EmailStatusOut, tags=["Administration"])
def email_status(p: Principal = Depends(require("settings.manage")), db: Session = Depends(get_db)):
    from datetime import timedelta

    from app.services.notifications import email_configured
    s = get_settings()
    since = utcnow() - timedelta(days=7)

    def count(*w):
        return db.scalar(select(func.count()).select_from(Notification).where(*w)) or 0
    last = db.scalar(select(Notification.email_last_error).where(Notification.email_last_error.isnot(None))
                     .order_by(Notification.id.desc()).limit(1))
    return EmailStatusOut(
        enabled=s.email_enabled, configured=email_configured(), smtp_host=s.smtp_host or "—", smtp_port=s.smtp_port,
        security="SSL/TLS" if s.smtp_ssl else ("STARTTLS" if s.smtp_starttls else "None"),
        from_address=s.smtp_from, from_name=s.smtp_from_name, portal_url=s.app_base_url,
        sent_last_7_days=count(Notification.email_status == "sent", Notification.created_at >= since),
        pending=count(Notification.email_status == "pending"), failed=count(Notification.email_status == "failed"),
        last_error=last)


class TestEmailIn(StrictIn):
    to: str | None = Field(None, max_length=254)


@router.post("/admin/email/test", tags=["Administration"])
def email_test(data: TestEmailIn, p: Principal = Depends(require("settings.manage")), db: Session = Depends(get_db)):
    from app.services.notifications import email_configured, send_test_email
    if not email_configured():
        raise BusinessRuleError("Email is not configured. Set EMAIL_ENABLED=true and the SMTP_* settings, "
                                "then restart the application.")
    to = (data.to or p.user.email).strip()
    if "@" not in to:
        raise BusinessRuleError("Enter a valid email address.", details=[{"field": "to"}])
    try:
        send_test_email(to, p.user.full_name)
    except Exception as exc:  # noqa: BLE001 - surface SMTP error to the administrator
        audit_p(db, p, "admin.email_test", detail={"to": to}, outcome="failure")
        db.commit()
        raise BusinessRuleError(f"Sending failed: {str(exc)[:300]}")
    audit_p(db, p, "admin.email_test", detail={"to": to})
    db.commit()
    return {"message": f"Test email sent to {to}."}


# ------------------------------------------------------------------ admin: announcements
class AnnouncementIn(StrictIn):
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=3, max_length=2000)
    severity: str = Field("info", pattern="^(info|warning|outage)$")
    hours: int | None = Field(None, ge=1, le=24 * 90)   # show for N hours; empty = until removed


class AnnouncementAdminOut(BaseModel):
    id: int
    title: str
    body: str
    severity: str
    starts_at: datetime
    ends_at: datetime | None
    active: bool
    created_by: str | None


def _ann_out(a) -> AnnouncementAdminOut:
    now = utcnow()
    return AnnouncementAdminOut(id=a.id, title=a.title, body=a.body, severity=a.severity, starts_at=a.starts_at,
                                ends_at=a.ends_at, active=a.starts_at <= now and (a.ends_at is None or a.ends_at > now),
                                created_by=db_user_name(a))


def db_user_name(a) -> str | None:
    from sqlalchemy.orm import object_session
    if not a.created_by:
        return None
    u = object_session(a).get(User, a.created_by)
    return u.full_name if u else None


@router.get("/admin/announcements", response_model=list[AnnouncementAdminOut], tags=["Administration"])
def list_announcements(p: Principal = Depends(require("ticket.manage_all")), db: Session = Depends(get_db)):
    from app.models import Announcement
    return [_ann_out(a) for a in db.scalars(select(Announcement).order_by(Announcement.starts_at.desc()).limit(50))]


@router.post("/admin/announcements", response_model=AnnouncementAdminOut, status_code=201, tags=["Administration"])
def create_announcement(data: AnnouncementIn, p: Principal = Depends(require("ticket.manage_all")),
                        db: Session = Depends(get_db)):
    """Post a banner everyone sees (e.g. 'Email is down 3–4 pm')."""
    from datetime import timedelta

    from app.models import Announcement
    now = utcnow()
    a = Announcement(title=data.title.strip(), body=data.body.strip(), severity=data.severity, starts_at=now,
                     ends_at=now + timedelta(hours=data.hours) if data.hours else None, created_by=p.id)
    db.add(a)
    db.flush()
    audit_p(db, p, "announcement.create", entity_type="announcement", entity_id=a.id, detail={"title": a.title})
    db.commit()
    return _ann_out(a)


@router.post("/admin/announcements/{aid}/end", response_model=AnnouncementAdminOut, tags=["Administration"])
def end_announcement(aid: int, p: Principal = Depends(require("ticket.manage_all")), db: Session = Depends(get_db)):
    from app.models import Announcement
    a = db.get(Announcement, aid)
    if not a:
        raise NotFound("Announcement not found.")
    a.ends_at = utcnow()
    audit_p(db, p, "announcement.end", entity_type="announcement", entity_id=a.id)
    db.commit()
    return _ann_out(a)


@router.delete("/admin/announcements/{aid}", status_code=204, tags=["Administration"])
def delete_announcement(aid: int, p: Principal = Depends(require("ticket.manage_all")), db: Session = Depends(get_db)):
    from fastapi import Response

    from app.models import Announcement
    a = db.get(Announcement, aid)
    if not a:
        raise NotFound("Announcement not found.")
    db.delete(a)
    audit_p(db, p, "announcement.delete", entity_type="announcement", entity_id=aid)
    db.commit()
    return Response(status_code=204)
