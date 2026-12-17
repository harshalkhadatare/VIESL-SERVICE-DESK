from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_principal, require
from app.core.database import get_db
from app.core.errors import BusinessRuleError
from app.models import Ticket
from app.services import dashboard as dash
from app.services.access import ticket_visibility_clause

router = APIRouter(prefix="/dashboard", tags=["Dashboards"])


@router.get("/employee")
def employee(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    recent = db.scalars(select(Ticket).where(Ticket.requester_id == p.id)
                        .order_by(Ticket.updated_at.desc()).limit(6)).all()
    return {
        "summary": dash.employee_summary(db, p),
        "recent": [{"number": t.number, "subject": t.subject, "status": {"code": t.status.code, "name": t.status.name},
                    "priority": t.priority.code, "updated_at": t.updated_at,
                    "assignee": t.assignee.full_name if t.assignee else None} for t in recent],
    }


@router.get("/my-trend")
def my_trend(period: str = Query("6m", pattern="^(30d|6m|12m)$"), p: Principal = Depends(get_principal),
             db: Session = Depends(get_db)):
    """My own tickets over time — raised vs resolved, how fast, by category and status."""
    return dash.my_trend(db, p, period, p.user.timezone)


@router.get("/admin-home")
def admin_home(p: Principal = Depends(require("dashboard.ops")), db: Session = Depends(get_db)):
    """Simple admin dashboard: tickets needing attention, my open work, team this week."""
    return dash.admin_home(db, p, p.user.timezone)


@router.get("/ops")
def ops(start: date | None = None, end: date | None = None, category_id: int | None = None,
        department_id: int | None = None, group_id: int | None = None, assignee_id: int | None = None,
        desk: str | None = Query(None, pattern="^(it|erp|all)$"),
        p: Principal = Depends(require("dashboard.ops")), db: Session = Depends(get_db)):
    tz = p.user.timezone
    today = datetime.now(ZoneInfo(tz)).date()
    end = end or today
    start = start or end - timedelta(days=13)
    if start > end:
        raise BusinessRuleError("Start date must be before end date.")
    if (end - start).days > 366:
        raise BusinessRuleError("Date range cannot exceed one year.")
    return dash.ops_summary(db, p, start=start, end=end, tz=tz, category_id=category_id,
                            department_id=department_id, group_id=group_id, assignee_id=assignee_id, desk=desk)


@router.get("/backdate-locks")
def backdate_locks(desk: str | None = Query(None, pattern="^(it|erp|all)$"),
                   p: Principal = Depends(require("dashboard.ops")), db: Session = Depends(get_db)):
    """⏱ Back-date locks still open (as per approval), the soonest deadline first."""
    from app.models import BackdateLock
    from app.services.backdate_lock import lock_out
    stmt = (select(BackdateLock, Ticket).join(Ticket, Ticket.id == BackdateLock.ticket_id)
            .where(BackdateLock.closed_at.is_(None), ticket_visibility_clause(p)))
    if desk in ("it", "erp"):
        stmt = stmt.where(BackdateLock.desk == desk)
    rows = db.execute(stmt.order_by(BackdateLock.until, BackdateLock.id)).all()
    return {"items": [{**lock_out(lk), "number": t.number, "subject": t.subject,
                       "requester": t.requester.full_name, "requester_code": t.requester.employee_code}
                      for lk, t in rows]}


@router.get("/ratings")
def ratings(start: date | None = None, end: date | None = None, category_id: int | None = None,
            department_id: int | None = None, group_id: int | None = None, assignee_id: int | None = None,
            desk: str | None = Query(None, pattern="^(it|erp|all)$"), rating: int | None = Query(None, ge=1, le=5),
            p: Principal = Depends(require("dashboard.ops")), db: Session = Depends(get_db)):
    """⭐ Satisfaction drill-down: each employee's rating and note per ticket (same tickets as the KPI)."""
    tz = p.user.timezone
    end = end or datetime.now(ZoneInfo(tz)).date()
    start = start or end - timedelta(days=13)
    if start > end:
        raise BusinessRuleError("Start date must be before end date.")
    return dash.ratings_list(db, p, start=start, end=end, tz=tz, rating=rating, category_id=category_id,
                             department_id=department_id, group_id=group_id, assignee_id=assignee_id, desk=desk)


@router.get("/sla")
def sla_report(start: date | None = None, end: date | None = None,
               desk: str | None = Query(None, pattern="^(it|erp|all)$"),
               state: str | None = Query(None, pattern="^[a-z_,]{1,80}$"), q: str | None = Query(None, max_length=60),
               p: Principal = Depends(require("dashboard.ops")), db: Session = Depends(get_db)):
    """SLA details per ticket (IT administrators only)."""
    tz = p.user.timezone
    today = datetime.now(ZoneInfo(tz)).date()
    end = end or today
    start = start or end - timedelta(days=13)
    if start > end:
        raise BusinessRuleError("Start date must be before end date.")
    if (end - start).days > 366:
        raise BusinessRuleError("Date range cannot exceed one year.")
    return dash.sla_report(db, p, start=start, end=end, tz=tz, desk=desk, state=state, q=q)


@router.get("/search")
def global_search(q: str = Query(min_length=2, max_length=100), p: Principal = Depends(get_principal),
                  db: Session = Depends(get_db)):
    """Universal search over the tickets (and tasks) the user may see, employees and knowledge articles.
    Each result says where the words were found (description, message, attachment, …) with a short snippet."""
    from sqlalchemy import func, or_

    from app.models import KnowledgeArticle, User
    from app.services import search
    from app.services import tasks as task_svc
    term = search.clean(q)
    tickets = db.scalars(select(Ticket).where(ticket_visibility_clause(p), search.ticket_match(p, term))
                         .order_by(Ticket.updated_at.desc()).limit(8)).all()
    people = []
    if p.can("ticket.work") or p.can("ticket.view_all"):
        people_q = select(User.id).where(or_(search.like(User.full_name, term), search.like(User.employee_code, term),
                                             search.like(User.email, term)))
        counts = db.execute(select(User.full_name, User.employee_code, func.count(Ticket.id))
                            .join(Ticket, Ticket.requester_id == User.id)
                            .where(User.id.in_(people_q), ticket_visibility_clause(p))
                            .group_by(User.id, User.full_name, User.employee_code)
                            .order_by(func.count(Ticket.id).desc()).limit(5)).all()
        people = [{"name": n, "employee_code": c, "tickets": k} for n, c, k in counts]
    tasks = []
    if task_svc.can_use(p):
        from app.models.task import Task
        rows = db.scalars(select(Task).where(Task.is_deleted.is_(False), task_svc.scope_clause(p),
                                             search.task_match(p, term))
                          .order_by(Task.updated_at.desc()).limit(5)).all()
        tasks = [{"number": t.number, "title": t.title, "status": t.status.replace("_", " ").capitalize(),
                  **search.task_hit(db, t, term)} for t in rows]
    arts = db.scalars(select(KnowledgeArticle).where(KnowledgeArticle.status == "published", or_(
        search.like(KnowledgeArticle.title, term), search.like(KnowledgeArticle.keywords, term),
        search.like(KnowledgeArticle.problem, term), search.like(KnowledgeArticle.solution, term))).limit(5)).all()
    return {
        "tickets": [{"number": t.number, "subject": t.subject, "status": t.status.name,
                     "requester": t.requester.full_name, "requester_code": t.requester.employee_code,
                     **search.ticket_hit(db, p, t, term)}
                    for t in tickets],
        "people": people,
        "tasks": tasks,
        "articles": [{"id": a.id, "title": a.title} for a in arts],
    }
