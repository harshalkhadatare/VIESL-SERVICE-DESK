"""⏱ ERP back-date locks.

An employee has pending work in an old period; the GM approves (on paper) N days; IT opens the back-date lock in the
ERP and records it on the ticket when resolving/closing it (ERP-IT tickets only, optional).

* Days are working days — Sundays never count. Opened Wed 17 Dec for 5 days → Thu 18, Fri 19, Sat 20, Mon 22,
  Tue 23: the lock must be closed on Tue 23 Dec. An exact date on a Sunday moves to Monday.
* 10:00 AM (office time zone), one working day before the deadline: the employee is told (bell, email, phone).
* 10:00 AM on the deadline day, and every working day after until someone clicks "Lock closed": the IT admins of
  the department that resolved the ticket are told (bell, email, phone). The employee is told only once.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.core.config import get_settings
from app.core.errors import BusinessRuleError
from app.models import BackdateLock, Ticket, utcnow

REMIND_AT = time(10, 0)
MAX_DAYS = 60
SUNDAY = 6


def is_working_day(d: date) -> bool:
    return d.weekday() != SUNDAY


def add_working_days(start: date, n: int) -> date:
    """`n` working days after `start` (Sundays skipped; `start` itself doesn't count)."""
    d = start
    while n > 0:
        d += timedelta(days=1)
        if is_working_day(d):
            n -= 1
    return d


def previous_working_day(d: date) -> date:
    d -= timedelta(days=1)
    while not is_working_day(d):
        d -= timedelta(days=1)
    return d


def working_days_between(a: date, b: date) -> int:
    """Working days after `a` up to and including `b` (negative when `b` is before `a`)."""
    if b == a:
        return 0
    sign, lo, hi = (1, a, b) if b > a else (-1, b, a)
    n, d = 0, lo
    while d < hi:
        d += timedelta(days=1)
        if is_working_day(d):
            n += 1
    return sign * n


def office_today(now: datetime | None = None) -> tuple[date, datetime]:
    z = ZoneInfo(get_settings().app_timezone)
    local = (now or utcnow()).astimezone(z)
    return local.date(), local


def lock_desk(p: Principal, t: Ticket) -> str:
    """Whose admins get the reminders: the department that resolved it (ERP-IT tickets → ERP-IT admins)."""
    if t.desk in ("it", "erp"):
        return t.desk
    d = getattr(p.user, "desk", None)
    return d if d in ("it", "erp") else "erp"


def current_lock(db: Session, ticket_id: int) -> BackdateLock | None:
    """The open lock, else the most recent one."""
    return db.scalars(select(BackdateLock).where(BackdateLock.ticket_id == ticket_id)
                      .order_by(BackdateLock.closed_at.isnot(None), BackdateLock.id.desc()).limit(1)).first()


def set_lock(db: Session, p: Principal, t: Ticket, *, days: int | None, until: date | None,
             approved_by: str | None, note: str | None) -> BackdateLock:
    """Open (or change) the back-date lock timer on an ERP-IT ticket."""
    if t.desk not in ("erp", "both"):
        raise BusinessRuleError("Back-date locks are only for ERP-IT tickets.")
    today, _ = office_today()
    if days is not None:
        if not 1 <= days <= MAX_DAYS:
            raise BusinessRuleError(f"Days must be between 1 and {MAX_DAYS}.", details=[{"field": "lock_days"}])
        deadline = add_working_days(today, days)
    elif until is not None:
        deadline = until
        while not is_working_day(deadline):
            deadline += timedelta(days=1)                       # a Sunday deadline moves to Monday
        if deadline <= today:
            raise BusinessRuleError("The lock date must be after today.", details=[{"field": "lock_until"}])
        if deadline > add_working_days(today, MAX_DAYS):
            raise BusinessRuleError(f"At most {MAX_DAYS} working days.", details=[{"field": "lock_until"}])
    else:
        raise BusinessRuleError("Give the number of days or the date.", details=[{"field": "lock_days"}])
    lock = db.scalars(select(BackdateLock).where(BackdateLock.ticket_id == t.id, BackdateLock.closed_at.is_(None))).first()
    if lock is None:
        lock = BackdateLock(ticket_id=t.id)
        db.add(lock)
    lock.desk = lock_desk(p, t)
    lock.days = days
    lock.until = deadline
    lock.approved_by = (approved_by or "").strip()[:120] or None
    lock.note = (note or "").strip()[:300] or None
    lock.opened_by, lock.opened_at = p.id, utcnow()
    lock.user_reminded_at, lock.admin_reminded_on, lock.admin_reminders = None, None, 0
    db.flush()
    from app.services import audit_trail
    audit_trail.lock_event(db, t, p.id, "Back-date lock opened",
                           f"{f'{days} working days' if days else 'Exact date'} · close on {deadline:%d %b %Y}"
                           + (f" · approved by {lock.approved_by}" if lock.approved_by else "")
                           + (f" · {lock.note}" if lock.note else ""))
    return lock


def close_lock(db: Session, p: Principal, t: Ticket) -> BackdateLock:
    lock = db.scalars(select(BackdateLock).where(BackdateLock.ticket_id == t.id, BackdateLock.closed_at.is_(None))).first()
    if lock is None:
        raise BusinessRuleError("There is no open back-date lock on this ticket.")
    lock.closed_at, lock.closed_by = utcnow(), p.id
    db.flush()
    from app.services import audit_trail
    audit_trail.lock_event(db, t, p.id, "Back-date lock closed", f"Deadline was {lock.until:%d %b %Y}")
    return lock


def lock_out(lock: BackdateLock | None) -> dict | None:
    if lock is None:
        return None
    today, _ = office_today()
    left = working_days_between(today, lock.until)
    return {
        "id": lock.id, "days": lock.days, "until": lock.until, "approved_by": lock.approved_by, "note": lock.note,
        "desk": lock.desk, "opened_at": lock.opened_at, "opened_by": lock.opener.full_name if lock.opener else None,
        "closed_at": lock.closed_at, "closed_by": lock.closer.full_name if lock.closer else None,
        "open": lock.closed_at is None, "days_left": left,
        "state": "closed" if lock.closed_at else ("overdue" if lock.until < today else "due" if lock.until == today else
                                                  "soon" if left <= 1 else "running"),
        "admin_reminders": lock.admin_reminders,
    }


def run_lock_reminders(db: Session, now: datetime | None = None) -> dict:
    """Runs with the background jobs; does nothing before 10:00 AM office time (and nothing on Sundays)."""
    from app.services.notifications import notify
    from app.services.staff import desk_staff_ids
    stats = {"user": 0, "admin": 0}
    today, local = office_today(now)
    if local.time() < REMIND_AT or not is_working_day(today):
        return stats
    open_locks = db.scalars(select(BackdateLock).where(BackdateLock.closed_at.is_(None))).all()
    for lock in open_locks:
        t = lock.ticket
        if t is None:
            continue
        until_txt = f"{lock.until:%a, %d %b %Y}"
        # the employee: once, one working day before the deadline
        if lock.user_reminded_at is None and previous_working_day(lock.until) <= today < lock.until:
            if notify(db, t.requester_id, "backdate_lock_ending",
                      f"⏱ Back-date access for {t.number} ends tomorrow ({lock.until:%d %b})",
                      f"Your ERP back-date access (as per approval{f' of {lock.approved_by}' if lock.approved_by else ''}) "
                      f"is open until {until_txt}. Please finish your pending entries before then.",
                      t, dedupe_key=f"lock-user:{lock.id}:{lock.until.isoformat()}"):
                stats["user"] += 1
            lock.user_reminded_at = utcnow()
        # the admins of that department: on the deadline day, then every working day until it is marked closed
        if lock.until <= today and lock.admin_reminded_on != today:
            late = working_days_between(lock.until, today)
            who = t.requester.full_name + (f" ({t.requester.employee_code})" if t.requester.employee_code else "")
            given = f"{lock.days} days" if lock.days else f"until {lock.until:%d %b}"
            title = (f"⏱ {given} completed — close the back-date lock for {t.number}" if late == 0 else
                     f"⏱ Still open: back-date lock for {t.number} — {late} working day{'s' if late != 1 else ''} past the deadline")
            body = (f"{who} — back-date lock opened{f' as per approval of {lock.approved_by}' if lock.approved_by else ''}, "
                    f"deadline {until_txt}.{f' Note: {lock.note}.' if lock.note else ''} "
                    "Close the lock in the ERP, then click “Lock closed” on the ticket.")
            for uid in desk_staff_ids(db, lock.desk):
                if notify(db, uid, "backdate_lock_due", title, body, t,
                          dedupe_key=f"lock-admin:{lock.id}:{today.isoformat()}:{uid}"):
                    stats["admin"] += 1
            lock.admin_reminded_on = today
            lock.admin_reminders += 1
    db.commit()
    return stats

