-- Vision Infra Service Desk: delete all TEST data, keep all users and settings.
-- Run the whole thing at once in pgAdmin (Query Tool → F5). All-or-nothing: if any line fails, nothing is deleted.
BEGIN;

DELETE FROM ticket_attachment_blobs;
DELETE FROM ticket_attachments;
DELETE FROM ticket_comments;
DELETE FROM ticket_history;
DELETE FROM ticket_assignments;
DELETE FROM ticket_relationships;
DELETE FROM ticket_watchers;
DELETE FROM ticket_user_flags;
DELETE FROM ticket_erp_details;
DELETE FROM backdate_locks;          -- ⏱ back-date lock timers
DELETE FROM satisfaction_ratings;
DELETE FROM sla_tracking;
DELETE FROM automation_execution_logs;
DELETE FROM idempotency_keys;
DELETE FROM knowledge_article_versions;
DELETE FROM knowledge_articles;
DELETE FROM announcements;
DELETE FROM task_attachment_blobs;
DELETE FROM task_attachments;
DELETE FROM task_events;
DELETE FROM task_assignees;
DELETE FROM task_reads;
DELETE FROM notifications;
DELETE FROM tickets;
DELETE FROM tasks;
DELETE FROM upload_chunks;
DELETE FROM refresh_tokens;
DELETE FROM audit_logs;
-- the audit trail (only if this version of the system has created it yet)
DO $$ BEGIN IF to_regclass('public.audit_trail') IS NOT NULL THEN DELETE FROM audit_trail; END IF; END $$;
DELETE FROM ticket_sequences;          -- numbering starts again from 000001
UPDATE users SET failed_logins = 0, locked_until = NULL;

COMMIT;

-- Check: users unchanged, everything else 0
SELECT (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM tickets) AS tickets,
       (SELECT count(*) FROM tasks) AS tasks, (SELECT count(*) FROM notifications) AS notifications,
       (SELECT count(*) FROM audit_logs) AS audit_log;
