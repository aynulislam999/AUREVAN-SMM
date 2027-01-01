# Changelog: redesign and deposit fix

## Deposit fixes
- Stuck or fake hashes could fill the verifier's batch of 50 and stop every later payment from being credited (reproduced in a test).
- Saving the admin payment form stored the shown values, which then silently overrode Railway variables.
- Unreadable saved settings broke `/api/v1/config`; they now fall back to Railway variables and are reported.
- Pasted spaces, quotes or line breaks in values are ignored; BscScan links are accepted as the hash.
- A hash not found for 2 hours is rejected and can be resubmitted.
- Deposits are checked every 20 seconds in their own loop; the deposit screen refreshes itself.
- Admin: source of each payment value, RPC connection test, reset to Railway variables.
- Unchanged on purpose: the customer must send the exact amount shown. This stops one customer claiming another's payment.

## Design and branding
- New navy and teal design for the customer site and Admin Panel; icons; desktop sidebar; new logo.

## Files
### REPLACE FILE
- `admin/admin.css`
- `admin/admin.js`
- `admin/assets/aurevan-logo.png`
- `admin/index.html`
- `backend/app/main.py`
- `backend/app/routes/admin.py`
- `backend/app/routes/reseller.py`
- `backend/app/services/deposits.py`
- `docs/API.md`
- `docs/DATABASE.md`
- `docs/ENVIRONMENT.md`
- `docs/TEST_REPORT.md`
- `web/app.css`
- `web/app.js`
- `web/aurevan-logo.png`
- `web/index.html`

### NEW FILE
- `admin/assets/favicon.png`
- `backend/app/database/migrations/004_deposit_checks.sql`
- `backend/tests/test_deposit_fix.py`
- `web/apple-touch-icon.png`
- `web/favicon.png`
- `CHANGELOG.md`
- `GITHUB_UPDATE.md`

### Removed
None. The old logo images are overwritten by the new logo at the same paths.
