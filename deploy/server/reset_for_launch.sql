-- =====================================================================================================
--  Vision Infra Service Desk — remove all TEST data before go-live
--
--  KEEPS:   every user and their details (name, Employee ID, company, department, email, phone,
--           password, roles, IT department, active/inactive), support groups and their members,
--           categories, SLA rules, business hours and holidays, routing rules, email settings and
--           all other settings.
--  DELETES: all tickets, tasks, comments, history, attachments (files), notifications,
--           satisfaction ratings, SLA timers, knowledge-base articles, announcements, the audit log
--           and all sign-in sessions (everyone signs in again).
--  RESETS:  ticket and task numbers start again from 000001 (IT-26-000001, TSK-26-000001 …).
--
--  Run on the database server (takes a backup first — see the steps you were given):
--     sudo -u postgres psql -d servicedesk -1 -v ON_ERROR_STOP=1 -f reset_for_launch.sql
--  "-1" runs everything as ONE transaction: if any line fails, nothing at all is deleted.
-- =====================================================================================================

\echo ''
\echo '--- BEFORE ---'
SELECT (SELECT count(*) FROM users)            AS users,
       (SELECT count(*) FROM tickets)          AS tickets,
       (SELECT count(*) FROM tasks)            AS tasks,
       (SELECT count(*) FROM notifications)    AS notifications,
       (SELECT count(*) FROM audit_logs)       AS audit_log;

-- One statement for every table that holds test activity. No CASCADE on purpose: if any other table
-- pointed at these, PostgreSQL would stop with an error and delete nothing — users can never be touched.
TRUNCATE TABLE
    ticket_attachment_blobs, ticket_attachments, ticket_comments, ticket_history, ticket_assignments,
    ticket_relationships, ticket_watchers, ticket_user_flags, ticket_erp_details, backdate_locks, satisfaction_ratings,
    sla_tracking, automation_execution_logs, idempotency_keys,
    knowledge_article_versions, knowledge_articles, announcements,
    task_attachment_blobs, task_attachments, task_events, task_assignees, task_reads,
    notifications, tickets, tasks,
    upload_chunks, refresh_tokens, audit_logs
RESTART IDENTITY;

-- the audit trail (only if this version of the system has created it yet)
DO $$ BEGIN IF to_regclass('public.audit_trail') IS NOT NULL THEN DELETE FROM audit_trail; END IF; END $$;

-- Numbering starts again from 000001
DELETE FROM ticket_sequences;

-- Clean sign-in state for everyone (keeps passwords)
UPDATE users SET failed_logins = 0, locked_until = NULL;

\echo ''
\echo '--- AFTER (users must be the same number as before; everything else 0) ---'
SELECT (SELECT count(*) FROM users)            AS users,
       (SELECT count(*) FROM tickets)          AS tickets,
       (SELECT count(*) FROM tasks)            AS tasks,
       (SELECT count(*) FROM notifications)    AS notifications,
       (SELECT count(*) FROM audit_logs)       AS audit_log;
