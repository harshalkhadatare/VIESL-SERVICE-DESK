# Roles & permissions

There are exactly **two roles**. All checks run on the server for every request.

| Capability | Employee | IT Administrator |
|---|:-:|:-:|
| Raise tickets, add comments and images/PDFs to own tickets | ✓ | ✓ |
| See own tickets | ✓ | ✓ |
| See **all** tickets (IT, ERP-IT and All tickets views; IT administrators start on their own department) | | ✓ |
| Export the ticket list to Excel | | ✓ |
| Confirm / reopen (within 7 days) / cancel own ticket, rate the service | ✓ | ✓ |
| Delete own ticket permanently (until it is resolved) | ✓ | ✓ |
| Delete any ticket | | ✓ |
| Work tickets: change status, resolve, reply, internal notes, link tickets | | ✓ |
| Assign tickets to any IT administrator (⋮ menu or ticket page), move between teams | | ✓ |
| Change priority | | ✓ |
| Operations dashboard, CSV export | | ✓ |
| Knowledge base (read) | ✓ | ✓ |
| Add users (email optional), change roles, activate/deactivate | | ✓ |
| Delete a user permanently (with the tickets they raised) | | ✓ |
| Post / end announcements | | ✓ |
| Email notification settings & test email | | ✓ |
| Audit log | | ✓ |

Rules
- Tickets can only be assigned to active users with the IT Administrator role.
- Employees only ever see tickets they raised themselves (enforced on the server; checked on every start-up).
- Internal notes, internal attachments and root-cause notes are for **IT administrators only**: employees, Manager L1/L2 and the Managing Director never see or write them, and they are left out of everyone else's Excel/CSV exports.
- Tickets an employee cannot see return **404**, so ticket numbers cannot be guessed.
- An administrator cannot remove their own administrator role, deactivate or delete themselves, or delete the last active IT Administrator.
- Roles from earlier versions (engineer, team lead, management, department viewer) are converted automatically the
  next time `python -m app.seed` runs: IT roles become IT Administrator, others become Employee.

Verified by `backend/tests/test_permission_matrix.py` (every row above is exercised against the real API).
