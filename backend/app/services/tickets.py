"""Ticket domain service. All business rules for the lifecycle live here, not in routers or UI."""
import re
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.core.errors import BusinessRuleError, Conflict, Forbidden, NotFound
from app.models import (
    Category, IdempotencyKey, SatisfactionRating, StatusTransition, Subcategory, SupportGroup,
    Ticket, TicketAssignment, TicketComment, TicketErpDetail, TicketHistory, TicketRelationship, TicketSequence,
    TicketStatus, TicketWatcher, User, utcnow,
)
from app.schemas.tickets import AssignIn, CommentIn, PriorityChangeIn, StatusChangeIn, TicketCreate
from app.services import sla as sla_svc
from app.services.access import can_assign_ticket, can_work_ticket, get_visible_ticket, is_requester
from app.services.audit import audit_p
from app.services.notifications import notify
from app.services.routing import priority_for, route_ticket
from app.services.settings_service import get_int
from app.services.staff import desk_staff_ids, group_staff_ids, is_it_staff

DESK_NAME = {"it": "IT", "erp": "ERP-IT", "both": "IT + ERP-IT"}

INITIAL_STATUS = "SUBMITTED"
FINAL_STATUSES = {"CLOSED", "CANCELLED"}
# Staff moving a ticket into these counts as the first response
RESPONSE_STATUSES = {"IN_PROGRESS", "PENDING_EMPLOYEE", "RESOLVED", "PENDING_VENDOR", "PENDING_CHANGE"}


# ------------------------------------------------------------------ helpers
def check_version(t: Ticket, expected: int) -> None:
    if t.version != expected:
        raise Conflict("This ticket was updated by someone else. Reload to see the latest changes.",
                       details=[{"current_version": t.version}])


def add_history(db: Session, t: Ticket, field: str, old, new, actor_id: int | None,
                reason: str | None = None, internal: bool = False) -> None:
    db.add(TicketHistory(ticket_id=t.id, field=field, old_value=None if old is None else str(old)[:500],
                         new_value=None if new is None else str(new)[:500], reason=reason,
                         actor_id=actor_id, is_internal=internal))
    from app.services import audit_trail
    audit_trail.ticket_change(db, t, field, old, new, actor_id, reason, internal)


TICKET_PREFIX = {"it": "IT", "erp": "ERP", "both": "ITERP"}


def next_ticket_number(db: Session, year: int, desk: str = "it") -> str:
    """IT-26-000001 / ERP-26-000001 / ITERP-26-000001 — each department counts on its own, restarting each year."""
    series = TICKET_PREFIX.get(desk, "IT")
    for _ in range(3):
        seq = db.scalar(select(TicketSequence).where(TicketSequence.series == series, TicketSequence.year == year)
                        .with_for_update())
        if seq is None:
            try:
                with db.begin_nested():
                    seq = TicketSequence(series=series, year=year, last_value=0)
                    db.add(seq)
                    db.flush()
            except IntegrityError:
                continue
        seq.last_value += 1
        db.flush()
        return f"{series}-{year % 100:02d}-{seq.last_value:06d}"
    raise Conflict("Could not allocate a ticket number, please retry.")


def _tokens(s: str) -> set[str]:
    stop = {"the", "a", "an", "is", "not", "in", "on", "of", "to", "and", "for", "my", "i", "with", "unable", "issue"}
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 2 and w not in stop}


def find_duplicates(db: Session, p: Principal, subject: str, category_id: int | None, limit: int = 5):
    since = utcnow() - timedelta(days=get_int(db, "duplicate_lookback_days"))
    stmt = select(Ticket).where(Ticket.created_at >= since, Ticket.status_code.notin_(list(FINAL_STATUSES)))
    if not p.can("ticket.view_all") and not p.can("ticket.view_group"):
        stmt = stmt.where(Ticket.requester_id == p.id)  # employees only see their own possible duplicates
    if category_id:
        stmt = stmt.where(Ticket.category_id == category_id)
    want = _tokens(subject)
    if not want:
        return []
    out = []
    for t in db.scalars(stmt.order_by(Ticket.created_at.desc()).limit(300)).all():
        have = _tokens(t.subject)
        if not have:
            continue
        score = len(want & have) / len(want | have)
        if score >= 0.4:
            out.append({"number": t.number, "subject": t.subject, "status": t.status.name,
                        "created_at": t.created_at, "score": round(score, 2)})
    return sorted(out, key=lambda x: -x["score"])[:limit]


def _group_leads(db: Session, group_id: int | None) -> list[int]:
    """IT staff to alert for a group (kept name for compatibility)."""
    return group_staff_ids(db, group_id)


def _assigned_line(t: Ticket) -> str:
    return f"Assigned to: {t.assignee.label}" if t.assignee else "Assigned to: not yet assigned"


# ------------------------------------------------------------------ create
def create_ticket(db: Session, p: Principal, data: TicketCreate, idempotency_key: str | None = None) -> Ticket:
    if idempotency_key:
        existing = db.scalar(select(IdempotencyKey).where(IdempotencyKey.user_id == p.id,
                                                          IdempotencyKey.key == idempotency_key))
        if existing:
            return db.get(Ticket, existing.ticket_id)

    custom = " ".join((data.custom_category or "").split()) or None
    if custom:   # no category fitted: the employee typed one → the department's "Other" category
        from app.seed import OTHER_CODES
        cat = db.scalar(select(Category).where(Category.code == OTHER_CODES[data.desk or "it"]))
        data.subcategory_id = None
    elif data.category_id is None:
        raise BusinessRuleError("Select a category, or choose “Other — type your own”.",
                                details=[{"field": "category_id"}])
    else:
        cat = db.get(Category, data.category_id)
    if not cat or not cat.is_active:
        raise BusinessRuleError("Select a valid category.", details=[{"field": "category_id"}])
    if data.subcategory_id:
        sub = db.get(Subcategory, data.subcategory_id)
        if not sub or sub.category_id != cat.id or not sub.is_active:
            raise BusinessRuleError("Subcategory does not belong to the selected category.",
                                    details=[{"field": "subcategory_id"}])
    desk = data.desk or cat.desk
    if desk in ("it", "erp") and cat.desk != desk:
        raise BusinessRuleError(f"“{cat.name}” is handled by {DESK_NAME[cat.desk]}. Choose {DESK_NAME[cat.desk]} "
                                "or “Both”, or pick another category.", details=[{"field": "category_id"}])
    if data.erp and not cat.uses_erp_fields:
        raise BusinessRuleError("ERP details are only accepted for ERP categories.", details=[{"field": "erp"}])

    now = utcnow()
    prio = priority_for(db, data.impact, data.urgency)
    user = p.user
    t = Ticket(
        number=next_ticket_number(db, now.year, desk), ticket_type=data.ticket_type or cat.default_ticket_type,
        subject=data.subject, description=data.description,
        requester_id=user.id, department_id=user.department_id, location_id=user.location_id,  # never from client
        category_id=cat.id, subcategory_id=data.subcategory_id, custom_category=custom,
        impact=data.impact, urgency=data.urgency,
        priority_id=prio.id, status_code=INITIAL_STATUS, contact_method=data.contact_method,
        created_by=user.id, created_at=now, updated_at=now, desk=desk,
    )
    md_admin = None
    if "top_management" in p.roles:
        # The Managing Director's tickets are private: only the MD and the IT administrator they choose see them.
        if not data.assign_to_id or not is_it_staff(db, data.assign_to_id):
            raise BusinessRuleError("Choose the IT administrator who should handle this ticket.",
                                    details=[{"field": "assign_to_id"}])
        md_admin = data.assign_to_id
        t.is_restricted = True
    elif data.assign_to_id:
        raise BusinessRuleError("Only the Managing Director chooses the IT administrator when raising a ticket.")
    db.add(t)
    db.flush()
    t.category, t.priority = cat, prio

    if data.erp:
        db.add(TicketErpDetail(ticket_id=t.id, **data.erp.model_dump()))
    db.add(TicketWatcher(ticket_id=t.id, user_id=user.id))
    add_history(db, t, "created", None, t.number, user.id)
    sla_svc.start_sla(db, t, now)

    # Routing
    group_id, assignee_id, method = route_ticket(db, t, data.erp.erp_module if data.erp else None)
    if md_admin:
        assignee_id, method = md_admin, "manual"
    if group_id:
        t.support_group_id = group_id
        add_history(db, t, "support_group", None, db.get(SupportGroup, group_id).name, None, "Automatic routing")
    if assignee_id:
        t.assignee_id, t.assigned_at = assignee_id, now
        old = t.status_code
        t.status_code = "ASSIGNED"
        add_history(db, t, "status", old, "ASSIGNED", None, f"Auto-assigned ({method})")
        add_history(db, t, "assignee", None, db.get(User, assignee_id).full_name, None)
    db.add(TicketAssignment(ticket_id=t.id, support_group_id=group_id, assignee_id=assignee_id,
                            assigned_by=None, method=method if group_id else "none", reason="Initial routing"))

    if data.related_ticket_number:
        rel = db.scalar(select(Ticket).where(Ticket.number == data.related_ticket_number,
                                             Ticket.requester_id == user.id))
        if rel:
            db.add(TicketRelationship(source_ticket_id=t.id, target_ticket_id=rel.id, relation_type="related",
                                      created_by=user.id))

    if idempotency_key:
        db.add(IdempotencyKey(user_id=user.id, key=idempotency_key[:80], ticket_id=t.id))

    db.flush()
    db.refresh(t)
    notify(db, user.id, "ticket_created", f"{t.number} received",
           f"We received your request '{t.subject}'.\n{_assigned_line(t)}", t, dedupe_key=f"created:{t.id}")
    if assignee_id:
        notify(db, assignee_id, "ticket_assigned", f"{t.number} assigned to you",
               f"{t.subject}\nRaised by {user.label} · {prio.code}", t,
               dedupe_key=f"assigned:{t.id}:{assignee_id}:{now.timestamp()}")
    # every new ticket is emailed to the administrators of the chosen department (IT / ERP-IT / both)
    for uid in ([] if t.is_restricted else desk_staff_ids(db, t.desk)):
        if uid in (assignee_id, user.id):
            continue
        notify(db, uid, "ticket_created", f"New {DESK_NAME[t.desk]} ticket {t.number} from {user.full_name}",
               f"{t.subject}\nRaised by {user.label} · {prio.code} {prio.name}"
               + ("" if assignee_id else "\nNot assigned yet — open it to assign or accept."), t,
               dedupe_key=f"created-staff:{t.id}:{uid}")
    _check_recurring(db, t)
    audit_p(db, p, "ticket.create", entity_type="ticket", entity_id=t.number,
            detail={"category": cat.code, "custom_category": custom, "priority": prio.code})
    return t


def _settle_desk(db: Session, t: Ticket, assignee: User | None, actor_id: int | None) -> None:
    """A 'Both' ticket assigned to an IT or ERP-IT administrator now belongs to that team only, so only that
    team gets its future emails (reopen, replies when unassigned, deadline alerts)."""
    if t.desk == "both" and assignee is not None and assignee.desk in ("it", "erp"):
        from app.services.email_template import DESK_NAME as NAMES
        add_history(db, t, "desk", NAMES["both"], NAMES[assignee.desk], actor_id,
                    f"Assigned to {assignee.full_name} ({NAMES[assignee.desk]})")
        t.desk = assignee.desk


def _check_recurring(db: Session, t: Ticket) -> None:
    threshold = get_int(db, "recurring_issue_threshold")
    if threshold <= 0:
        return
    since = utcnow() - timedelta(hours=24)
    stmt = select(func.count()).select_from(Ticket).where(Ticket.category_id == t.category_id,
                                                          Ticket.created_at >= since)
    if t.subcategory_id:
        stmt = stmt.where(Ticket.subcategory_id == t.subcategory_id)
    n = db.scalar(stmt)
    if n >= threshold:
        bucket = utcnow().strftime("%Y%m%d")
        for lead in _group_leads(db, t.support_group_id):
            notify(db, lead, "sla_warning", f"Recurring issue: {n} '{t.category.name}' tickets in 24h",
                   "Consider raising a problem record or a known-error article.", t,
                   dedupe_key=f"recurring:{t.category_id}:{t.subcategory_id}:{bucket}:{lead}")


# ------------------------------------------------------------------ lifecycle
def _transition_table(db: Session) -> dict:
    """{from_code: [(to_code, actor)]} and {code: status}, cached 5 minutes (configuration data)."""
    from app.core.cache import cached

    def load():
        table: dict = {}
        for r in db.scalars(select(StatusTransition)):
            table.setdefault(r.from_code, []).append((r.to_code, r.actor))
        statuses = {s.code: (s.code, s.name, s.sort_order) for s in db.scalars(select(TicketStatus))}
        return table, statuses
    return cached("transitions", 300, load)


def allowed_transitions(db: Session, p: Principal, t: Ticket) -> list:
    from types import SimpleNamespace
    table, statuses = _transition_table(db)
    rows = [SimpleNamespace(to_code=to, actor=actor) for to, actor in table.get(t.status_code, [])]
    staff = can_work_ticket(p, t)
    req = is_requester(p, t)
    codes = []
    for r in rows:
        if (r.actor in ("staff", "any") and staff) or (r.actor in ("requester", "any") and req):
            if r.to_code == "REOPENED" and not staff and not _within_reopen_window(db, t):
                continue
            codes.append(r.to_code)
    if not codes:
        return []
    out = [SimpleNamespace(code=c, name=n, sort_order=o) for c, n, o in
           sorted((statuses[c] for c in set(codes) if c in statuses), key=lambda x: x[2])]
    return out


def _within_reopen_window(db: Session, t: Ticket) -> bool:
    if not t.resolved_at:
        return False
    return utcnow() - t.resolved_at <= timedelta(days=get_int(db, "reopen_window_days"))


def change_status(db: Session, p: Principal, number: str, data: StatusChangeIn) -> Ticket:
    t = get_visible_ticket(db, p, number, for_update=True)
    check_version(t, data.expected_version)
    target = data.to_status.upper()
    allowed = {s.code for s in allowed_transitions(db, p, t)}
    if target not in allowed:
        raise BusinessRuleError(f"Cannot move ticket from {t.status.name} to {target}.")
    rule = db.scalar(select(StatusTransition).where(StatusTransition.from_code == t.status_code,
                                                    StatusTransition.to_code == target))
    if rule and rule.requires_reason and not (data.reason and data.reason.strip()):
        raise BusinessRuleError("A reason is required for this change.", details=[{"field": "reason"}])

    now = utcnow()
    old = t.status_code
    staff = can_work_ticket(p, t)

    if target == "RESOLVED":
        notes = (data.resolution_notes or "").strip()
        rtype = data.resolution_type
        if t.desk in ("erp", "both"):
            # ERP-IT: say what kind of fix it was; a Master Data change needs no resolution note
            if not rtype:
                raise BusinessRuleError("Choose the resolution type: ERP Issue, Deletion or Master Data.",
                                        details=[{"field": "resolution_type"}])
            if rtype == "master_data" and not notes:
                notes = "Master data updated."
        else:
            rtype = None
        if len(notes) < 5:
            raise BusinessRuleError("Resolution notes (at least 5 characters) are required to resolve.",
                                    details=[{"field": "resolution_notes"}])
        if rtype != t.resolution_type:
            add_history(db, t, "resolution_type", t.resolution_type, rtype, p.id)
        t.resolution_type = rtype
        cause = (data.root_cause or "").strip()
        if len(cause) < 3:
            raise BusinessRuleError("Root cause (at least 3 characters) is required to resolve — it goes into the "
                                    "Excel report.", details=[{"field": "root_cause"}])
        if t.resolution_notes != notes:
            add_history(db, t, "resolution_notes", None, "updated", p.id)
        t.resolution_notes = notes
        if t.root_cause != cause:
            add_history(db, t, "root_cause", None, "recorded", p.id, internal=True)
        t.root_cause = cause
        t.resolved_at = now
    if target in ("IN_PROGRESS", "ASSIGNED") and t.assignee_id is None and staff:
        t.assignee_id, t.assigned_at = p.id, now
        db.add(TicketAssignment(ticket_id=t.id, support_group_id=t.support_group_id, assignee_id=p.id,
                                assigned_by=p.id, method="self", reason="Picked up while changing status"))
        add_history(db, t, "assignee", None, p.user.full_name, p.id)
    if target == "CLOSED":
        t.closed_at, t.closed_by = now, p.id
        t.closure_reason = "confirmed" if is_requester(p, t) and not staff else "staff"
    if target == "CANCELLED":
        t.closed_at, t.closed_by, t.closure_reason = now, p.id, "cancelled"
    if target == "REOPENED":
        t.reopen_count += 1
        t.resolved_at = None
        t.closed_at = None

    if (data.lock_days or data.lock_until) and target in ("RESOLVED", "CLOSED"):
        if not staff:
            raise BusinessRuleError("Only IT can open a back-date lock.")
        from app.services.backdate_lock import set_lock
        set_lock(db, p, t, days=data.lock_days, until=None if data.lock_days else data.lock_until,
                 approved_by=data.lock_approved_by, note=data.lock_note)

    t.status_code = target
    sla_svc.on_status_change(db, t, old, target, now)
    if staff and target in RESPONSE_STATUSES:
        sla_svc.record_first_response(t, now)
    add_history(db, t, "status", old, target, p.id, data.reason)
    t.updated_at = now
    db.flush()
    db.refresh(t)

    # Notifications: requester hears about meaningful public changes; staff about reopen
    if target == "PENDING_EMPLOYEE":
        notify(db, t.requester_id, "info_requested", f"{t.number}: more information needed",
               f"{data.reason or 'IT needs more information.'}\n{_assigned_line(t)}", t)
    elif target == "RESOLVED":
        notify(db, t.requester_id, "ticket_resolved", f"{t.number} resolved",
               f"Resolution: {t.resolution_notes}\nResolved by {p.user.full_name}. "
               "Please confirm the fix, or reopen if the issue persists.", t)
    elif target == "REOPENED":
        for uid in ([t.assignee_id] if t.assignee_id else desk_staff_ids(db, t.desk)):
            notify(db, uid, "ticket_reopened", f"{t.number} reopened by {p.user.full_name}", data.reason, t)
    elif not is_requester(p, t):   # every other change made by IT reaches the employee
        notify(db, t.requester_id, "ticket_closed" if target == "CLOSED" else "status_changed",
               f"{t.number} is now {t.status.name}",
               (f"Note from IT: {data.reason}\n" if data.reason else "") + _assigned_line(t), t)
    elif target in ("CLOSED", "CANCELLED") and t.assignee_id and t.assignee_id != p.id:
        notify(db, t.assignee_id, "status_changed", f"{t.number} {t.status.name.lower()} by {p.user.full_name}",
               data.reason, t)

    audit_p(db, p, "ticket.status", entity_type="ticket", entity_id=t.number, detail={"from": old, "to": target})
    return t


def assign(db: Session, p: Principal, number: str, data: AssignIn) -> Ticket:
    """Assign to an IT administrator and/or move to another support team. IT administrators only."""
    t = get_visible_ticket(db, p, number, for_update=True)
    check_version(t, data.expected_version)
    if not can_assign_ticket(p, t):
        raise Forbidden("Only IT administrators can assign tickets.")
    if t.status_code in FINAL_STATUSES:
        raise BusinessRuleError("Closed or cancelled tickets cannot be reassigned.")
    group = t.support_group
    if data.support_group_id is not None:
        group = db.get(SupportGroup, data.support_group_id)
        if not group or not group.is_active:
            raise BusinessRuleError("Select a valid support team.")
    if data.assignee_id is not None and not is_it_staff(db, data.assignee_id):
        raise BusinessRuleError("Tickets can only be assigned to an active IT administrator.")
    if t.is_restricted and not data.assignee_id:
        raise BusinessRuleError("The Managing Director's tickets must stay assigned to an IT administrator.")

    now = utcnow()
    moving_group = group is not None and group.id != t.support_group_id
    old_group = t.support_group.name if t.support_group else None
    old_assignee = t.assignee.full_name if t.assignee else None
    if group is not None:
        t.support_group_id = group.id
    t.assignee_id = data.assignee_id
    if data.assignee_id:
        t.assigned_at = now
        _settle_desk(db, t, db.get(User, data.assignee_id), p.id)
    db.add(TicketAssignment(ticket_id=t.id, support_group_id=t.support_group_id, assignee_id=data.assignee_id,
                            assigned_by=p.id, method="manual", reason=data.reason))
    if moving_group:
        add_history(db, t, "support_group", old_group, group.name, p.id, data.reason)
    new_assignee = db.get(User, data.assignee_id).full_name if data.assignee_id else None
    if new_assignee != old_assignee:
        add_history(db, t, "assignee", old_assignee, new_assignee, p.id, data.reason)
    if data.assignee_id and t.status_code in ("SUBMITTED", "TRIAGED", "REOPENED", "NEW"):
        old = t.status_code
        t.status_code = "ASSIGNED"
        sla_svc.on_status_change(db, t, old, "ASSIGNED", now)
        add_history(db, t, "status", old, "ASSIGNED", p.id)
    t.updated_at = now
    db.flush()
    db.refresh(t)
    stamp = now.timestamp()
    if new_assignee != old_assignee:
        if data.assignee_id and data.assignee_id != p.id:
            notify(db, data.assignee_id, "ticket_assigned", f"{t.number} assigned to you by {p.user.full_name}",
                   f"{t.subject}\nRaised by {t.requester.label} · {t.priority.code}"
                   + (f"\nNote: {data.reason}" if data.reason else ""), t,
                   dedupe_key=f"assigned:{t.id}:{data.assignee_id}:{stamp}")
        if t.requester_id != p.id:
            notify(db, t.requester_id, "ticket_assigned",
                   f"{t.number} assigned to {new_assignee}" if new_assignee else f"{t.number} returned to the IT queue",
                   _assigned_line(t), t, dedupe_key=f"assigned-req:{t.id}:{stamp}")
    if moving_group and t.requester_id != p.id and new_assignee == old_assignee:
        notify(db, t.requester_id, "ticket_assigned", f"{t.number} moved to the {group.name} team",
               _assigned_line(t), t, dedupe_key=f"moved-req:{t.id}:{stamp}")
    if moving_group and not data.assignee_id:
        for uid in _group_leads(db, group.id):
            if uid != p.id:
                notify(db, uid, "ticket_assigned", f"{t.number} moved to {group.name} — not assigned",
                       data.reason or t.subject, t, dedupe_key=f"moved:{t.id}:{uid}:{stamp}")
    audit_p(db, p, "ticket.assign", entity_type="ticket", entity_id=t.number,
            detail={"group": group.code if group else None, "assignee_id": data.assignee_id})
    return t


def accept(db: Session, p: Principal, number: str, expected_version: int) -> Ticket:
    t = get_visible_ticket(db, p, number, for_update=True)
    check_version(t, expected_version)
    if not p.can("ticket.accept") or not can_work_ticket(p, t):
        raise Forbidden("You cannot accept this ticket.")
    if t.assignee_id not in (None, p.id):
        raise BusinessRuleError("Ticket is already assigned to another engineer. Ask your lead to reassign.")
    if t.status_code not in ("SUBMITTED", "TRIAGED", "ASSIGNED", "REOPENED"):
        raise BusinessRuleError("Only queued tickets can be accepted.")
    now = utcnow()
    if t.assignee_id is None:
        t.assignee_id, t.assigned_at = p.id, now
        db.add(TicketAssignment(ticket_id=t.id, support_group_id=t.support_group_id, assignee_id=p.id,
                                assigned_by=p.id, method="self", reason="Accepted"))
        add_history(db, t, "assignee", None, p.user.full_name, p.id)
    old = t.status_code
    t.status_code = "IN_PROGRESS"
    sla_svc.on_status_change(db, t, old, "IN_PROGRESS", now)
    sla_svc.record_first_response(t, now)
    add_history(db, t, "status", old, "IN_PROGRESS", p.id, "Accepted by engineer")
    t.updated_at = now
    db.flush()
    db.refresh(t)
    notify(db, t.requester_id, "status_changed", f"{t.number} is being worked on",
           f"{p.user.full_name} has picked up your ticket.\n{_assigned_line(t)}", t)
    audit_p(db, p, "ticket.accept", entity_type="ticket", entity_id=t.number)
    return t


def change_priority(db: Session, p: Principal, number: str, data: PriorityChangeIn) -> Ticket:
    t = get_visible_ticket(db, p, number, for_update=True)
    check_version(t, data.expected_version)
    if not p.can("ticket.set_priority") or not (can_assign_ticket(p, t) or p.can("ticket.manage_all")):
        raise Forbidden("Only team leads or administrators can change priority.")
    if t.status_code in FINAL_STATUSES:
        raise BusinessRuleError("Closed tickets cannot be re-prioritised.")
    new_p = priority_for(db, data.impact, data.urgency)
    old_code = t.priority.code
    t.impact, t.urgency, t.priority_id = data.impact, data.urgency, new_p.id
    t.priority = new_p
    sla_svc.on_priority_change(db, t)  # re-targets from the ORIGINAL start time — never resets the clock
    add_history(db, t, "priority", old_code, new_p.code, p.id, data.reason)
    t.updated_at = utcnow()
    db.flush()
    db.refresh(t)
    if old_code != new_p.code and t.requester_id != p.id:
        notify(db, t.requester_id, "status_changed", f"{t.number} priority changed to {new_p.code} {new_p.name}",
               (f"Reason: {data.reason}\n" if data.reason else "") + _assigned_line(t), t)
    audit_p(db, p, "ticket.priority", entity_type="ticket", entity_id=t.number,
            detail={"from": old_code, "to": new_p.code})
    return t


def add_comment(db: Session, p: Principal, number: str, data: CommentIn) -> TicketComment:
    t = get_visible_ticket(db, p, number, for_update=True)
    staff = can_work_ticket(p, t)
    md = p.can("ticket.comment_any")          # Top management: may comment (reply or internal note) on any ticket
    from app.services.access import sees_internal
    if data.is_internal and not (sees_internal(p) and p.can("ticket.comment_internal")):
        raise Forbidden("Internal notes are for IT administrators only.")
    if not data.is_internal and not (staff or md or is_requester(p, t) or p.can("ticket.manage_all")):
        raise Forbidden("You cannot comment on this ticket.")
    if t.status_code in FINAL_STATUSES and not data.is_internal:
        raise BusinessRuleError("This ticket is closed. Raise a new ticket or ask IT to reopen it.")
    now = utcnow()
    c = TicketComment(ticket_id=t.id, author_id=p.id, body=data.body, is_internal=data.is_internal, created_at=now)
    from app.services import audit_trail
    audit_trail.ticket_comment(db, t, p.id, data.body, data.is_internal)
    db.add(c)
    if staff and not data.is_internal:
        sla_svc.record_first_response(t, now)
        notify(db, t.requester_id, "comment_added", f"New reply on {t.number} from {p.user.full_name}",
               data.body[:300], t)
        if t.assignee_id and t.assignee_id not in (p.id, t.requester_id):   # another admin answered on your ticket
            notify(db, t.assignee_id, "comment_added", f"{p.user.full_name} replied on {t.number}",
                   data.body[:300], t)
    elif is_requester(p, t) and not staff:
        if t.status_code == "PENDING_EMPLOYEE":  # requester answered — resume work and SLA
            old = t.status_code
            t.status_code = "IN_PROGRESS"
            sla_svc.on_status_change(db, t, old, "IN_PROGRESS", now)
            add_history(db, t, "status", old, "IN_PROGRESS", None, "Requester responded")
        # every admin of the ticket's desk hears about it (bell, email, phone) — the assigned one first
        for uid in dict.fromkeys(u for u in [t.assignee_id, *desk_staff_ids(db, t.desk)] if u and u != p.id):
            notify(db, uid, "comment_added", f"{p.user.full_name} replied on {t.number}", data.body[:300], t)
    elif md and not staff:
        # Top management comment: IT always hears about it; the requester only when it's a reply (not a note).
        # It does not count as IT's first response and does not change the status or SLA.
        title = f"{p.user.full_name} (Top management) commented on {t.number}"
        targets = [t.assignee_id] if t.assignee_id else desk_staff_ids(db, t.desk)
        if not data.is_internal:
            targets = [t.requester_id, *targets]
        for uid in dict.fromkeys(u for u in targets if u and u != p.id):
            notify(db, uid, "comment_added", title, data.body[:300], t)
    db.flush()
    # Touch updated_at without bumping the optimistic-lock version: a comment must not
    # invalidate a colleague's pending status change.
    db.execute(update(Ticket).where(Ticket.id == t.id).values(updated_at=now)
               .execution_options(synchronize_session=False))
    db.refresh(c)
    audit_p(db, p, "ticket.comment", entity_type="ticket", entity_id=t.number,
            detail={"internal": data.is_internal})
    return c


def rate(db: Session, p: Principal, number: str, rating: int, comment: str | None) -> SatisfactionRating:
    t = get_visible_ticket(db, p, number)
    if not is_requester(p, t):
        raise Forbidden("Only the requester can rate this ticket.")
    if t.status_code not in ("RESOLVED", "CLOSED"):
        raise BusinessRuleError("You can rate a ticket once it is resolved.")
    if db.scalar(select(SatisfactionRating).where(SatisfactionRating.ticket_id == t.id)):
        raise Conflict("You have already rated this ticket.")
    r = SatisfactionRating(ticket_id=t.id, rating=rating, comment=comment, rated_by=p.id)
    db.add(r)
    add_history(db, t, "rating", None, str(rating), p.id)
    db.flush()
    return r


def link(db: Session, p: Principal, number: str, target_number: str, relation_type: str) -> None:
    t = get_visible_ticket(db, p, number)
    if not (p.can("ticket.link") and can_work_ticket(p, t)):
        raise Forbidden("You cannot link this ticket.")
    target = get_visible_ticket(db, p, target_number)
    if target.id == t.id:
        raise BusinessRuleError("A ticket cannot be linked to itself.")
    exists = db.scalar(select(TicketRelationship).where(
        TicketRelationship.source_ticket_id == t.id, TicketRelationship.target_ticket_id == target.id,
        TicketRelationship.relation_type == relation_type))
    if exists:
        raise Conflict("These tickets are already linked.")
    db.add(TicketRelationship(source_ticket_id=t.id, target_ticket_id=target.id, relation_type=relation_type,
                              created_by=p.id))
    add_history(db, t, "link", None, f"{relation_type} {target.number}", p.id)
    audit_p(db, p, "ticket.link", entity_type="ticket", entity_id=t.number,
            detail={"target": target.number, "type": relation_type})


def get_relations(db: Session, p: Principal, t: Ticket) -> list[dict]:
    from app.services.access import ticket_visibility_clause
    out = []
    rows = db.scalars(select(TicketRelationship).where(
        (TicketRelationship.source_ticket_id == t.id) | (TicketRelationship.target_ticket_id == t.id))).all()
    vis = ticket_visibility_clause(p)
    for r in rows:
        other_id = r.target_ticket_id if r.source_ticket_id == t.id else r.source_ticket_id
        other = db.scalar(select(Ticket).where(Ticket.id == other_id, vis))
        if other:  # never leak tickets the user cannot see
            out.append({"number": other.number, "subject": other.subject, "status": other.status.name,
                        "relation_type": r.relation_type,
                        "direction": "outgoing" if r.source_ticket_id == t.id else "incoming"})
    return out


def requester_label(t: Ticket) -> str:
    return t.requester.full_name if t.requester else "-"
