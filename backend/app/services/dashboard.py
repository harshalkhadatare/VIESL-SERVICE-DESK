"""Dashboard metrics computed from live database queries, scoped by ticket visibility."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.models import (
    Category, Department, Priority, SatisfactionRating, SLATracking, Ticket, TicketStatus, User, utcnow,
)
from app.services import sla as sla_svc
from app.services.access import ticket_visibility_clause
from app.services.business_time import business_minutes_between


def _local_day_bounds(tz: str, d: date) -> tuple[datetime, datetime]:
    z = ZoneInfo(tz)
    s = datetime.combine(d, time(0), z).astimezone(timezone.utc)
    return s, s + timedelta(days=1)


def employee_summary(db: Session, p: Principal) -> dict:
    base = select(func.count()).select_from(Ticket).where(Ticket.requester_id == p.id)
    open_codes = select(TicketStatus.code).where(TicketStatus.is_open.is_(True))
    return {
        "open": db.scalar(base.where(Ticket.status_code.in_(open_codes))),
        "awaiting_me": db.scalar(base.where(Ticket.status_code == "PENDING_EMPLOYEE")),
        "in_progress": db.scalar(base.where(Ticket.status_code.in_(["ASSIGNED", "IN_PROGRESS", "REOPENED"]))),
        "resolved": db.scalar(base.where(Ticket.status_code == "RESOLVED")),
        "closed": db.scalar(base.where(Ticket.status_code == "CLOSED")),
    }


def my_trend(db: Session, p: Principal, period: str, tz: str) -> dict:
    """The person's OWN tickets over time (raised vs resolved), for their home page.
    30d → by day, 6m → by week (Mon), 12m → by month. Only tickets they raised; nothing internal."""
    z = ZoneInfo(tz)
    today = datetime.now(z).date()
    if period == "30d":
        bucket, keys = "day", [today - timedelta(days=29 - i) for i in range(30)]
        key = lambda d: d                                                         # noqa: E731
    elif period == "6m":
        monday = today - timedelta(days=today.weekday())
        bucket, keys = "week", [monday - timedelta(weeks=25 - i) for i in range(26)]
        key = lambda d: d - timedelta(days=d.weekday())                           # noqa: E731
    else:
        first = today.replace(day=1)
        keys = []
        for i in range(11, -1, -1):
            y, m = first.year, first.month - i
            while m <= 0:
                y, m = y - 1, m + 12
            keys.append(date(y, m, 1))
        bucket, key = "month", (lambda d: d.replace(day=1))                       # noqa: E731
    start_local = datetime.combine(keys[0], datetime.min.time(), tzinfo=z)
    raised = dict.fromkeys(keys, 0)
    resolved = dict.fromkeys(keys, 0)
    mine = Ticket.requester_id == p.id
    rows = db.scalars(select(Ticket).where(mine, or_(Ticket.created_at >= start_local,
                                                     Ticket.done_at >= start_local))).all()
    hours, on_time, measured, by_cat = [], 0, 0, {}
    for t in rows:
        if t.created_at >= start_local:
            k = key(t.created_at.astimezone(z).date())
            if k in raised:
                raised[k] += 1
            name = t.category.name if t.category else (t.custom_category or "Other")
            by_cat[name] = by_cat.get(name, 0) + 1
        done = t.done_at                     # resolved, or closed without a resolution (e.g. no reply)
        if done and done >= start_local:
            k = key(done.astimezone(z).date())
            if k in resolved:
                resolved[k] += 1
            hours.append((done - t.created_at).total_seconds() / 3600)
            if t.sla is not None and t.sla.resolution_due_at is not None:
                measured += 1
                on_time += 0 if t.sla.resolution_breached else 1
    groups = {"Waiting for you": ["PENDING_EMPLOYEE"], "Being worked on": ["SUBMITTED", "ASSIGNED", "IN_PROGRESS",
              "REOPENED", "PENDING_VENDOR", "PENDING_APPROVAL", "PENDING_CHANGE"], "Resolved": ["RESOLVED"],
              "Closed": ["CLOSED"], "Cancelled": ["CANCELLED"]}
    counts = dict(db.execute(select(Ticket.status_code, func.count()).where(mine).group_by(Ticket.status_code)).all())
    label = {"day": lambda d: d.strftime("%d %b"), "week": lambda d: "Week of " + d.strftime("%d %b"),
             "month": lambda d: d.strftime("%b %Y")}[bucket]
    return {
        "period": period, "bucket": bucket,
        "points": [{"date": k, "label": label(k), "created": raised[k], "resolved": resolved[k]} for k in keys],
        "totals": {"raised": sum(raised.values()), "resolved": sum(resolved.values()),
                   "avg_resolution_hours": round(sum(hours) / len(hours), 1) if hours else None,
                   "on_time_percent": round(on_time * 100 / measured) if measured else None},
        "by_category": [{"label": k, "value": v} for k, v in sorted(by_cat.items(), key=lambda x: -x[1])[:6]],
        "by_status": [{"label": g, "value": sum(counts.get(c, 0) for c in codes)} for g, codes in groups.items()],
    }


def ops_scope(p: Principal, *, category_id=None, department_id=None, group_id=None, assignee_id=None, desk=None):
    """The tickets the operations dashboard counts (shared by its drill-down lists, so numbers always match)."""
    filters = [ticket_visibility_clause(p)]
    if category_id:
        filters.append(Ticket.category_id == category_id)
    if department_id:
        filters.append(Ticket.department_id == department_id)
    if group_id:
        filters.append(Ticket.support_group_id == group_id)
    if assignee_id:
        filters.append(Ticket.assignee_id == assignee_id)
    if desk in ("it", "erp"):   # IT or ERP-IT dashboard; "Both" tickets count in both
        filters.append(Ticket.desk.in_([desk, "both"]))
    return and_(*filters)


def ratings_list(db: Session, p: Principal, *, start: date, end: date, tz: str, rating: int | None = None,
                 **filters) -> dict:
    """Dashboard → Satisfaction: every rating behind the number — who rated which ticket, stars and comment.
    Same tickets as the KPI (raised in the date range, same filters)."""
    scope = ops_scope(p, **filters)
    range_start, _ = _local_day_bounds(tz, start)
    _, range_end = _local_day_bounds(tz, end)
    where = [scope, Ticket.created_at >= range_start, Ticket.created_at < range_end]
    dist = dict(db.execute(select(SatisfactionRating.rating, func.count()).join(Ticket, Ticket.id == SatisfactionRating.ticket_id)
                           .where(*where).group_by(SatisfactionRating.rating)).all())
    stmt = (select(SatisfactionRating, Ticket).join(Ticket, Ticket.id == SatisfactionRating.ticket_id).where(*where))
    if rating:
        stmt = stmt.where(SatisfactionRating.rating <= 2 if rating == 2 else SatisfactionRating.rating == rating)
    rows = db.execute(stmt.order_by(SatisfactionRating.created_at.desc()).limit(1000)).all()
    raters = {u.id: u for u in db.scalars(select(User).where(User.id.in_({r.rated_by for r, _ in rows} or {-1})))}
    total = sum(dist.values())
    return {
        "average": round(sum(k * v for k, v in dist.items()) / total, 2) if total else None,
        "count": total,
        "distribution": {str(k): int(dist.get(k, 0)) for k in (5, 4, 3, 2, 1)},
        "items": [{
            "number": t.number, "subject": t.subject, "desk": t.desk, "rating": r.rating, "comment": r.comment,
            "rated_at": r.created_at,
            "employee": {"name": raters[r.rated_by].full_name if r.rated_by in raters else "—",
                         "code": raters[r.rated_by].employee_code if r.rated_by in raters else None,
                         "company": raters[r.rated_by].company if r.rated_by in raters else None},
            "assignee": t.assignee.full_name if t.assignee else None,
            "category": t.category.name if t.category else None,
        } for r, t in rows],
    }


def ops_summary(db: Session, p: Principal, *, start: date, end: date, tz: str,
                category_id: int | None = None, department_id: int | None = None,
                group_id: int | None = None, assignee_id: int | None = None, desk: str | None = None) -> dict:
    now = utcnow()
    scope = ops_scope(p, category_id=category_id, department_id=department_id, group_id=group_id,
                      assignee_id=assignee_id, desk=desk)

    range_start, _ = _local_day_bounds(tz, start)
    _, range_end = _local_day_bounds(tz, end)
    today_start, today_end = _local_day_bounds(tz, datetime.now(ZoneInfo(tz)).date())
    open_codes = [c for c in db.scalars(select(TicketStatus.code).where(TicketStatus.is_open.is_(True)))]

    def count(*w):
        return db.scalar(select(func.count()).select_from(Ticket).where(scope, *w)) or 0

    # ---- live operational metrics (current state, not range-bound) — all in ONE query
    open_q = Ticket.status_code.in_(open_codes)
    live_sla = and_(open_q, SLATracking.paused_at.is_(None))

    def n(cond):
        return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)
    row = db.execute(
        select(n(open_q), n(and_(Ticket.created_at >= today_start, Ticket.created_at < today_end)),
               n(and_(open_q, Ticket.assignee_id.is_(None))), n(and_(open_q, Priority.code == "P1")),
               n(and_(live_sla, SLATracking.resolution_breached.is_(False), SLATracking.resolution_due_at >= now,
                      SLATracking.resolution_due_at < now + timedelta(hours=4))),
               n(and_(live_sla, Ticket.status_code != "RESOLVED",
                      (SLATracking.resolution_breached.is_(True)) | (SLATracking.resolution_due_at < now))),
               n(Ticket.status_code == "PENDING_EMPLOYEE"), n(Ticket.status_code == "PENDING_APPROVAL"),
               n(and_(Ticket.done_at >= today_start, Ticket.done_at < today_end)))
        .select_from(Ticket).join(Priority, Priority.id == Ticket.priority_id)
        .outerjoin(SLATracking, SLATracking.ticket_id == Ticket.id).where(scope)).one()
    live = dict(zip(["open", "new_today", "unassigned", "high", "approaching_sla", "overdue",
                     "pending_employee", "pending_approval", "resolved_today"], (int(x or 0) for x in row)))

    # ---- historical metrics for the selected range (by creation date)
    in_range = and_(scope, Ticket.created_at >= range_start, Ticket.created_at < range_end)
    rng = db.scalars(select(Ticket).where(in_range)).all()
    total = len(rng)
    specs: dict = {}
    fr = [b for b in (_bm(db, t, t.first_response_at, specs) for t in rng) if b is not None]
    rs = [b for b in (_bm(db, t, t.resolved_at, specs) for t in rng) if b is not None]
    resolved_rows = [t for t in rng if t.resolved_at and t.sla]
    met = sum(1 for t in resolved_rows if not t.sla.resolution_breached)
    reopened = sum(1 for t in rng if t.reopen_count > 0)
    csat = db.execute(select(func.avg(SatisfactionRating.rating * 1.0), func.count())
                      .join(Ticket, Ticket.id == SatisfactionRating.ticket_id).where(in_range)).one()

    by_cat = db.execute(select(Category.name, func.count()).join(Ticket, Ticket.category_id == Category.id)
                        .where(in_range).group_by(Category.name).order_by(func.count().desc())).all()
    by_dept = db.execute(select(func.coalesce(Department.name, "Unassigned"), func.count())
                         .select_from(Ticket).outerjoin(Department, Department.id == Ticket.department_id)
                         .where(in_range).group_by(Department.name).order_by(func.count().desc())).all()
    by_prio = db.execute(select(Priority.code, func.count()).join(Ticket, Ticket.priority_id == Priority.id)
                         .where(in_range).group_by(Priority.code).order_by(Priority.code)).all()

    workload_rows = db.execute(
        select(User.id, User.full_name,
               func.count(Ticket.id),
               func.sum(case((Ticket.priority.has(Priority.code == "P1"), 1), else_=0)))
        .join(Ticket, Ticket.assignee_id == User.id)
        .where(scope, open_q).group_by(User.id, User.full_name).order_by(func.count(Ticket.id).desc())
    ).all()

    # Daily trend (created vs resolved), local dates
    days = (end - start).days + 1
    z = ZoneInfo(tz)
    created_by_day = {start + timedelta(days=i): 0 for i in range(days)}
    resolved_by_day = dict.fromkeys(created_by_day, 0)
    for t in rng:
        d = t.created_at.astimezone(z).date()
        if d in created_by_day:
            created_by_day[d] += 1
    for (ra,) in db.execute(select(Ticket.done_at).where(
            scope, Ticket.done_at >= range_start, Ticket.done_at < range_end)).all():
        d = ra.astimezone(z).date()
        if d in resolved_by_day:
            resolved_by_day[d] += 1

    return {
        "generated_at": now,
        "range": {"start": start, "end": end, "timezone": tz},
        "live": live,
        "today": _today_block(db, scope, tz, now),
        "historical": {
            "created": total,
            "total_all_time": count(),        # every ticket ever raised (same filters, no date range)
            "avg_first_response_minutes": round(sum(fr) / len(fr)) if fr else None,
            "avg_resolution_minutes": round(sum(rs) / len(rs)) if rs else None,
            "sla_compliance_percent": round(met * 100 / len(resolved_rows), 1) if resolved_rows else None,
            "sla_measured": len(resolved_rows),
            "reopen_rate_percent": round(reopened * 100 / total, 1) if total else None,
            "csat_average": round(float(csat[0]), 2) if csat[0] is not None else None,
            "csat_responses": csat[1],
        },
        "by_category": [{"label": n, "value": c} for n, c in by_cat],
        "by_department": [{"label": n, "value": c} for n, c in by_dept],
        "by_priority": [{"label": n, "value": c} for n, c in by_prio],
        "workload": [{"user_id": i, "name": n, "open": c, "high": int(h or 0)} for i, n, c, h in workload_rows],
        "trend": [{"date": d, "created": created_by_day[d], "resolved": resolved_by_day[d]}
                  for d in created_by_day],
    }


def _today_block(db: Session, scope, tz: str, now: datetime) -> dict:
    """The dashboard's "Today" module: tickets raised today and resolved today (local day, same filters),
    compared with yesterday up to the same time, hour by hour, and the latest of each."""
    z = ZoneInfo(tz)
    local_now = now.astimezone(z)
    t0, t1 = _local_day_bounds(tz, local_now.date())
    y0 = t0 - timedelta(days=1)
    y_now = now - timedelta(days=1)              # yesterday, up to this time of day

    def cnt(*w):
        return db.scalar(select(func.count()).select_from(Ticket).where(scope, *w)) or 0

    raised = db.scalars(select(Ticket).where(scope, Ticket.created_at >= t0, Ticket.created_at < t1)
                        .order_by(Ticket.created_at.desc())).all()
    resolved = db.scalars(select(Ticket).where(scope, Ticket.done_at >= t0, Ticket.done_at < t1)
                          .order_by(Ticket.done_at.desc())).all()
    open_codes = set(db.scalars(select(TicketStatus.code).where(TicketStatus.is_open.is_(True))))
    hours = [{"hour": h, "raised": 0, "resolved": 0} for h in range(24)]
    for t in raised:
        hours[t.created_at.astimezone(z).hour]["raised"] += 1
    for t in resolved:
        hours[t.done_at.astimezone(z).hour]["resolved"] += 1

    def row(t: Ticket, at: datetime) -> dict:
        return {"number": t.number, "subject": t.subject, "priority": t.priority.code,
                "status": {"code": t.status.code, "name": t.status.name},
                "requester": t.requester.full_name, "requester_code": t.requester.employee_code,
                "assignee": t.assignee.full_name if t.assignee else None, "at": at}

    return {
        "date": local_now.date(),
        "raised": len(raised),
        "resolved": len(resolved),
        "raised_yesterday": cnt(Ticket.created_at >= y0, Ticket.created_at < y_now),
        "resolved_yesterday": cnt(Ticket.done_at >= y0, Ticket.done_at < y_now),
        "closed": cnt(Ticket.closed_at >= t0, Ticket.closed_at < t1),
        # of the tickets raised today:
        "raised_still_open": sum(1 for t in raised if t.status_code in open_codes and t.status_code != "RESOLVED"),
        "raised_unassigned": sum(1 for t in raised if t.assignee_id is None and t.status_code in open_codes),
        "raised_solved": sum(1 for t in raised if t.status_code in ("RESOLVED", "CLOSED")),
        "hours": hours,
        "now_hour": local_now.hour,
        "latest_raised": [row(t, t.created_at) for t in raised[:5]],
        "latest_resolved": [row(t, t.done_at) for t in resolved[:5]],
    }


def _bm(db: Session, t: Ticket, end: datetime | None, specs: dict) -> int | None:
    """Business minutes from creation to `end`; resolution time is net of SLA pauses."""
    if not end or not t.sla:
        return None
    if t.sla.calendar_id not in specs:
        specs[t.sla.calendar_id] = sla_svc.spec_for(db, t.sla.calendar_id)
    raw = business_minutes_between(t.created_at, end, specs[t.sla.calendar_id])
    return max(0, raw - (t.sla.paused_minutes if end == t.resolved_at else 0))


# ---------------------------------------------------------------- admin home (simple dashboard)
def admin_home(db: Session, p: Principal, tz: str) -> dict:
    """What needs attention now, my open work, and how the team is doing this week."""
    from app.services.staff import it_staff
    now = utcnow()
    vis = ticket_visibility_clause(p)
    open_codes = list(db.scalars(select(TicketStatus.code).where(TicketStatus.is_open.is_(True))))
    active = Ticket.status_code.in_([c for c in open_codes if c not in ("RESOLVED", "PENDING_EMPLOYEE")])

    rows = db.scalars(select(Ticket).outerjoin(SLATracking, SLATracking.ticket_id == Ticket.id)
                      .join(Priority, Priority.id == Ticket.priority_id)
                      .where(vis, active, (Ticket.assignee_id.is_(None)) | (SLATracking.resolution_breached.is_(True))
                             | (SLATracking.resolution_due_at < now + timedelta(hours=4))
                             | (Priority.code == "P1"))
                      .order_by(Priority.rank.asc(), SLATracking.resolution_due_at.asc()).limit(60)).all()

    def reason(t: Ticket) -> tuple[int, str, str]:
        s = t.sla
        paused = s is not None and s.paused_at is not None
        if s and not paused and (s.resolution_breached or s.resolution_due_at < now):
            return 0, "overdue", "Overdue"
        if t.assignee_id is None:
            return 1, "unassigned", "Needs an owner"
        if s and not paused and s.resolution_due_at < now + timedelta(hours=4):
            mins = max(1, int((s.resolution_due_at - now).total_seconds() // 60))
            return 2, "due", f"Due in {mins // 60}h {mins % 60}m" if mins >= 60 else f"Due in {mins}m"
        return 3, "high", "High priority"

    ranked = sorted(((reason(t), t) for t in rows), key=lambda x: (x[0][0], x[1].priority.rank, x[1].created_at))
    attention = [{
        "number": t.number, "subject": t.subject, "version": t.version, "priority": t.priority.code,
        "status": {"code": t.status.code, "name": t.status.name},
        "requester": t.requester.full_name, "requester_code": t.requester.employee_code,
        "assignee": t.assignee.full_name if t.assignee else None, "assignee_id": t.assignee_id,
        "created_at": t.created_at, "reason": r[1], "reason_label": r[2],
    } for r, t in ranked[:8]]

    my_open = db.scalar(select(func.count()).select_from(Ticket).where(
        vis, Ticket.assignee_id == p.id, Ticket.status_code.in_(open_codes), Ticket.status_code != "RESOLVED")) or 0

    week_start = now - timedelta(days=7)
    staff = it_staff(db)
    ids = [u.id for u in staff] or [-1]
    open_by = dict(db.execute(select(Ticket.assignee_id, func.count()).where(
        Ticket.assignee_id.in_(ids), Ticket.status_code.in_(open_codes), Ticket.status_code != "RESOLVED")
        .group_by(Ticket.assignee_id)).all())
    resolved_by = dict(db.execute(select(Ticket.assignee_id, func.count()).where(
        Ticket.assignee_id.in_(ids), Ticket.done_at >= week_start).group_by(Ticket.assignee_id)).all())
    rating_by = {a: (round(float(avg), 1), n) for a, avg, n in db.execute(
        select(Ticket.assignee_id, func.avg(SatisfactionRating.rating * 1.0), func.count())
        .join(Ticket, Ticket.id == SatisfactionRating.ticket_id)
        .where(Ticket.assignee_id.in_(ids), SatisfactionRating.created_at >= now - timedelta(days=30))
        .group_by(Ticket.assignee_id)).all()}
    team = sorted(({
        "user_id": u.id, "name": u.full_name, "employee_code": u.employee_code,
        "open": open_by.get(u.id, 0), "resolved_week": resolved_by.get(u.id, 0),
        "rating": rating_by.get(u.id, (None, 0))[0], "ratings": rating_by.get(u.id, (None, 0))[1],
        "is_me": u.id == p.id,
    } for u in staff), key=lambda x: (-x["resolved_week"], x["open"], x["name"]))
    return {"my_open": my_open, "attention": attention, "team": team,
            "attention_total": len(rows)}


# ---------------------------------------------------------------- SLA report (dashboard → SLA compliance)
def sla_report(db: Session, p: Principal, *, start: date, end: date, tz: str, desk: str | None = None,
               state: str | None = None, q: str | None = None) -> dict:
    """Ticket-by-ticket SLA details for tickets raised in the period: targets, due times, first response,
    resolution, business time used, pauses, breaches and escalation — plus a summary."""
    now = utcnow()
    range_start, _ = _local_day_bounds(tz, start)
    _, range_end = _local_day_bounds(tz, end)
    filters = [ticket_visibility_clause(p), Ticket.created_at >= range_start, Ticket.created_at < range_end]
    if desk in ("it", "erp"):
        filters.append(Ticket.desk.in_([desk, "both"]))
    if q:
        like = f"%{q.strip()}%"
        filters.append(Ticket.number.ilike(like) | Ticket.subject.ilike(like))
    tickets = db.scalars(select(Ticket).join(SLATracking, SLATracking.ticket_id == Ticket.id).where(*filters)
                         .order_by(Ticket.created_at.desc())).all()
    specs: dict = {}
    items = []
    for t in tickets:
        s = t.sla
        snap = sla_svc.sla_snapshot(db, t, now)
        if s.calendar_id not in specs:
            specs[s.calendar_id] = sla_svc.spec_for(db, s.calendar_id)
        spec = specs[s.calendar_id]
        resp_min = business_minutes_between(s.started_at, t.first_response_at, spec) if t.first_response_at else None
        stopped = t.status_code in ("RESOLVED", "CLOSED", "CANCELLED")
        used = snap["resolution_target_minutes"] - snap["remaining_business_minutes"]
        if t.status_code == "CANCELLED":
            st = "cancelled"
        elif stopped:
            st = "met" if not s.resolution_breached else "breached"
        else:
            st = snap["state"]          # on_track | at_risk | paused | breached
        if t.first_response_at:
            resp = "breached" if s.response_breached else "met"
        else:
            resp = "breached" if (s.response_breached or now > s.response_due_at) else "waiting"
        items.append({
            "number": t.number, "subject": t.subject, "desk": t.desk,
            "priority": {"code": t.priority.code, "name": t.priority.name},
            "status": {"code": t.status.code, "name": t.status.name},
            "category": t.category_label,
            "requester": t.requester.full_name, "requester_code": t.requester.employee_code,
            "assignee": t.assignee.full_name if t.assignee else None,
            "created_at": t.created_at, "sla_started_at": s.started_at,
            "response_target_minutes": s.response_target_minutes, "response_due_at": s.response_due_at,
            "first_response_at": t.first_response_at, "response_minutes": resp_min, "response_state": resp,
            "resolution_target_minutes": s.resolution_target_minutes, "resolution_due_at": s.resolution_due_at,
            "resolved_at": t.resolved_at, "closed_at": t.closed_at,
            "business_minutes_used": max(0, used), "percent_used": snap["percent_used"],
            "paused_minutes": s.paused_minutes, "is_paused": s.paused_at is not None,
            "escalation_level": s.escalation_level, "reopen_count": t.reopen_count,
            "state": st,
        })
    measured = [i for i in items if i["state"] in ("met", "breached")]
    met = sum(1 for i in measured if i["state"] == "met")
    responded = [i for i in items if i["response_state"] in ("met", "breached") and i["first_response_at"]]
    summary = {
        "total": len(items),
        "met": met, "breached": sum(1 for i in items if i["state"] == "breached"),
        "on_track": sum(1 for i in items if i["state"] == "on_track"),
        "at_risk": sum(1 for i in items if i["state"] == "at_risk"),
        "paused": sum(1 for i in items if i["state"] == "paused"),
        "compliance_percent": round(met * 100 / len(measured), 1) if measured else None,
        "response_met_percent": round(sum(1 for i in responded if i["response_state"] == "met") * 100 / len(responded), 1)
        if responded else None,
        "avg_response_minutes": round(sum(i["response_minutes"] for i in responded) / len(responded)) if responded else None,
        "avg_used_minutes": round(sum(i["business_minutes_used"] for i in measured) / len(measured)) if measured else None,
    }
    if state:
        wanted = set(state.split(","))
        items = [i for i in items if i["state"] in wanted]
    return {"generated_at": now, "range": {"start": start, "end": end, "timezone": tz}, "summary": summary,
            "items": items}
